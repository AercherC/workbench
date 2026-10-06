"""
工具调用执行器。

职责：统一执行参数校验、权限检查、重试、超时和事件发布。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：接收模型工具请求，定位工具并审批，执行 invoke，标准化结果后发布完成或失败事件。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from kama_claude.core.bus.events import (
    PermissionDeniedEvent,
    PermissionGrantedEvent,
    PermissionRequestedEvent,
    ToolCallFailedEvent,
    ToolCallFinishedEvent,
    ToolCallStartedEvent,
)
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import ToolCallBlock
from kama_claude.core.run_state import ExecutionPhase
from kama_claude.core.test_faults import crash_if
from kama_claude.core.tools.base import ToolResult
from kama_claude.core.tools.errors import RateLimitedError
from kama_claude.core.tools.registry import ToolRegistry

if TYPE_CHECKING:
    from kama_claude.core.permissions.manager import PermissionManager

_DEFAULT_TIMEOUT: float = 120.0
_MAX_RETRIES: int = 2
_RETRY_BASE_S: float = 2.0  # backoff base; tests can monkeypatch to 0
# 只重试瞬态类错误；runtime_error（bash 退出码非 0、文件不存在等）是确定性失败，
# 重试只会把同一条失败命令执行 3 遍（含 2s+4s 退避），由模型拿到错误自行换路
_RETRYABLE: frozenset[str] = frozenset({"rate_limited"})


def _now() -> str:
    return datetime.now(UTC).isoformat()


# 发布 ToolCallFailedEvent 并返回对应 ToolResult
async def _fail(
    bus: EventBus,
    run_id: str,
    tool_call: ToolCallBlock,
    error_class: str,
    error_message: str,
    elapsed_ms: int,
    *,
    attempt: int = 1,
    permission_reason: str | None = None,
    exit_code: int | None = None,
    workspace_changes: list[str] | None = None,
) -> ToolResult:
    await bus.publish(
        ToolCallFailedEvent(
            run_id=run_id,
            tool_use_id=tool_call.id,
            tool_name=tool_call.name,
            error_class=error_class,
            error_message=error_message,
            elapsed_ms=elapsed_ms,
            attempt=attempt,
            permission_reason=permission_reason,
            exit_code=exit_code,
            workspace_changes=workspace_changes,
            ts=_now(),
        )
    )
    return ToolResult(
        content=error_message,
        is_error=True,
        error_type=error_class,
        exit_code=exit_code,
        workspace_changes=workspace_changes,
    )


# 校验参数、检查权限、限时调用工具、发布进度事件，失败时指数退避重试，返回 ToolResult（不抛异常）
async def invoke_tool(
    registry: ToolRegistry,
    tool_call: ToolCallBlock,
    bus: EventBus,
    run_id: str,
    timeout: float = _DEFAULT_TIMEOUT,
    *,
    permission_manager: PermissionManager | None = None,
    session_id: str = "",
    workspace: Path | None = None,
    checkpoint_path: Path | None = None,
    execution_phase_callback: Callable[[ExecutionPhase], Awaitable[None]] | None = None,
) -> ToolResult:
    t0: float | None = None

    def elapsed() -> int:
        """返回本次实际执行的毫秒数；尚未进入实现时为 0。"""
        return int((time.monotonic() - t0) * 1000) if t0 is not None else 0

    tool = registry.get(tool_call.name)
    if tool is None:
        return await _fail(
            bus, run_id, tool_call,
            "runtime_error", f"unknown tool: {tool_call.name}", elapsed(),
        )

    if tool.params_model is not None:
        try:
            tool.params_model.model_validate(dict(tool_call.input))
        except ValidationError as exc:
            return await _fail(
                bus, run_id, tool_call,
                "schema_error", str(exc), elapsed(),
            )

    # 在创建权限等待项前完成工具自身的确定性前置检查。
    try:
        preflight = tool.preflight(dict(tool_call.input))
    except ValidationError as exc:
        return await _fail(
            bus, run_id, tool_call, "schema_error", str(exc), elapsed()
        )
    if not preflight.ok:
        return await _fail(
            bus,
            run_id,
            tool_call,
            preflight.error_type,
            preflight.content,
            elapsed(),
        )

    if permission_manager is not None:
        async def _emit_permission(raw: dict[str, Any]) -> None:
            await bus.publish(
                PermissionRequestedEvent(
                    **raw,
                    run_id=run_id,
                    cwd=(
                        str(tool_call.input.get("cwd"))
                        if tool_call.input.get("cwd") is not None
                        else None
                    ),
                    workspace_path=str(workspace) if workspace is not None else None,
                )
            )

        allowed, decision = await permission_manager.check_and_wait(
            tool_use_id=tool_call.id,
            tool_name=tool_call.name,
            params=dict(tool_call.input),
            session_id=session_id,
            event_emitter=_emit_permission,
            run_id=run_id,
            workspace=workspace,
            checkpoint_path=checkpoint_path,
        )
        if allowed:
            if execution_phase_callback is not None:
                await execution_phase_callback(ExecutionPhase.APPROVED)
            if decision not in ("auto_allow", "full_access"):
                await bus.publish(
                    PermissionGrantedEvent(
                        run_id=run_id,
                        tool_use_id=tool_call.id,
                        decision=decision,
                        reason=permission_manager.decision_reason(tool_call.id),
                        ts=_now(),
                    )
                )
        else:
            # policy reason 是唯一的策略原因来源；timeout/cancel/interrupted
            # 属于 invocation transport 终态，仍由本层覆盖为对应语义。
            policy_reason = permission_manager.decision_reason(
                tool_call.id,
                fallback="",
            )
            reason = {
                "timeout": "timeout",
                "cancelled": "cancelled",
                "interrupted": "interrupted",
            }.get(decision)
            if reason is None:
                if decision == "policy":
                    reason = policy_reason or "policy"
                elif decision == "unattended" and policy_reason == "workspace_boundary":
                    reason = policy_reason
                else:
                    reason = "explicit"
            if decision != "policy":
                await bus.publish(
                    PermissionDeniedEvent(
                        run_id=run_id,
                        tool_use_id=tool_call.id,
                        decision=decision,
                        reason=reason,
                        ts=_now(),
                    )
                )
            permission_error_class = {
                "timeout": "permission_timeout",
                "cancelled": "permission_cancelled",
                "interrupted": "permission_interrupted",
            }.get(decision, "permission_denied")
            if reason == "workspace_boundary":
                message = (
                    "Permission denied: command accesses outside the bound workspace. "
                    "Use workspace-local paths or an available structured file tool."
                )
            else:
                message = {
                    "timeout": "Permission request expired before a user response.",
                    "cancelled": "Permission request was cancelled before execution.",
                    "interrupted": "Permission request was interrupted before execution.",
                    "policy": "Permission denied by policy.",
                }.get(decision, "Permission denied by user.")
                message += " You may not execute this command."
            return await _fail(
                bus, run_id, tool_call,
                permission_error_class,
                message,
                elapsed(),
                permission_reason=reason,
            )
    elif execution_phase_callback is not None:
        # 未接入权限管理器时工具默认视为已批准，仍须留下恢复阶段。
        await execution_phase_callback(ExecutionPhase.APPROVED)

    for attempt in range(1, _MAX_RETRIES + 2):
        t0 = None
        error_class: str | None = None
        error_message: str | None = None
        result_exit_code: int | None = None
        result_workspace_changes: list[str] | None = None

        try:
            if execution_phase_callback is not None:
                await execution_phase_callback(ExecutionPhase.EXECUTING)
                crash_if("after_execution_started_saved")
            # 校验和审批均已通过；同一调用即使内部重试，也只发布一次 started。
            if attempt == 1:
                await bus.publish(
                    ToolCallStartedEvent(
                        run_id=run_id,
                        tool_use_id=tool_call.id,
                        tool_name=tool_call.name,
                        params=dict(tool_call.input),
                        ts=_now(),
                    )
                )
            # 每次 invoke 单独计时，排除审批、阶段持久化、事件处理和重试退避。
            t0 = time.monotonic()
            result = await asyncio.wait_for(
                tool.invoke(dict(tool_call.input)), timeout=timeout
            )
            result_workspace_changes = result.workspace_changes
            # 测试专用 W4 故障点：真实工具副作用完成后，结果尚未进入事件/检查点链路。
            crash_if("after_tool_execution_before_result")
            ms = elapsed()

            if result.is_error:
                error_class = result.error_type or "runtime_error"
                error_message = result.content
                result_exit_code = result.exit_code
            else:
                await bus.publish(
                    ToolCallFinishedEvent(
                        run_id=run_id,
                        tool_use_id=tool_call.id,
                        tool_name=tool_call.name,
                        elapsed_ms=ms,
                        output=result.content,
                        exit_code=result.exit_code,
                        workspace_changes=result.workspace_changes,
                        ts=_now(),
                    )
                )
                return result

        except RateLimitedError as exc:
            error_class = "rate_limited"
            error_message = str(exc)
        except TimeoutError:
            return await _fail(
                bus, run_id, tool_call,
                "timeout", f"tool timed out after {timeout}s", elapsed(),
                attempt=attempt,
                workspace_changes=result_workspace_changes,
            )
        except Exception as exc:
            error_class = "runtime_error"
            error_message = str(exc)

        assert error_class is not None and error_message is not None
        ms = elapsed()

        if error_class in _RETRYABLE and attempt <= _MAX_RETRIES:
            await bus.publish(
                ToolCallFailedEvent(
                    run_id=run_id,
                    tool_use_id=tool_call.id,
                    tool_name=tool_call.name,
                    error_class=error_class,
                    error_message=error_message,
                    elapsed_ms=ms,
                    attempt=attempt,
                    exit_code=result_exit_code,
                    workspace_changes=result_workspace_changes,
                    ts=_now(),
                )
            )
            await asyncio.sleep(_RETRY_BASE_S * (2 ** (attempt - 1)))
            continue

        return await _fail(
            bus, run_id, tool_call,
            error_class, error_message, ms,
            attempt=attempt,
            exit_code=result_exit_code,
            workspace_changes=result_workspace_changes,
        )

    # unreachable, but keeps mypy happy
    return ToolResult(content="internal error", is_error=True, error_type="runtime_error")

