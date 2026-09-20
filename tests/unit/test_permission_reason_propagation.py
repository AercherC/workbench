"""验证 workspace boundary 原因从策略层到 Agent-facing ToolResult 的完整透传。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from pydantic import BaseModel

from kama_claude.core.bus.events import (
    PermissionDeniedEvent,
    PermissionRequestedEvent,
    ToolCallFailedEvent,
    ToolCallStartedEvent,
)
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import ToolCallBlock
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.permissions.policy import (
    PermissionDecision,
    PermissionInteraction,
    PermissionMode,
    evaluate,
    evaluate_with_reason,
)
from kama_claude.core.tools.base import BaseTool, ToolPreflightResult, ToolResult
from kama_claude.core.tools.invocation import invoke_tool
from kama_claude.core.tools.registry import ToolRegistry


class _BashParams(BaseModel):
    """保留真实 bash 权限策略所需的 command 字段。"""

    command: str


class _BashProbe(BaseTool):
    """记录是否越过权限边界；所有测试中的拒绝都不应进入 invoke。"""

    name = "bash"
    description = "permission reason probe"
    input_schema: dict[str, object] = {"type": "object"}
    params_model = _BashParams

    def preflight(self, params: dict[str, object]) -> ToolPreflightResult:
        """让测试聚焦权限链，不引入 bash 执行副作用。"""
        return ToolPreflightResult()

    async def invoke(self, params: dict[str, object]) -> ToolResult:
        """若执行到这里，说明 deny 在 started 事件之后才发生，测试应失败。"""
        raise AssertionError("permission denial must happen before tool execution")


async def _invoke(
    tmp_path: Path,
    command: str,
    *,
    mode: PermissionMode = PermissionMode.FULL_ACCESS,
    interaction: PermissionInteraction = PermissionInteraction.UNATTENDED,
    timeout_s: float = 0.0,
    respond: str | None = None,
    cancel: bool = False,
) -> tuple[ToolResult, list[BaseModel], PermissionManager]:
    """通过真实 invocation 管线执行一次 bash，并可注入人工回复、超时或取消。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True)
    manager = PermissionManager(timeout_s=timeout_s)
    manager.set_mode("s1", mode)
    manager.set_interaction("s1", interaction)
    bus = EventBus()
    events: list[BaseModel] = []

    async def collect(event: BaseModel) -> None:
        """保存事件对象，便于同时检查 permission 和 tool 生命周期。"""
        events.append(event)

    bus.subscribe(collect)
    registry = ToolRegistry()
    registry.register(_BashProbe())
    call = ToolCallBlock(id="permission-reason", name="bash", input={"command": command})
    task = asyncio.create_task(
        invoke_tool(
            registry,
            call,
            bus,
            "run-1",
            permission_manager=manager,
            session_id="s1",
            workspace=workspace,
        )
    )
    if respond is not None or cancel:
        await asyncio.sleep(0)
        if respond is not None:
            manager.respond(call.id, respond)
        if cancel:
            manager.cancel_session("s1")
    result = await task
    return result, events, manager


def test_policy_detailed_evaluation_preserves_decision_and_reason(tmp_path: Path) -> None:
    """策略仍返回 ASK，同时为越界命令附加 workspace_boundary 原因。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    params = {"command": "ls .."}

    evaluation = evaluate_with_reason(
        "bash", params, workspace=workspace, cwd=workspace, mode=PermissionMode.FULL_ACCESS
    )

    assert evaluation.decision is PermissionDecision.ASK
    assert evaluation.reason == "workspace_boundary"
    assert evaluate(
        "bash", params, workspace=workspace, cwd=workspace, mode=PermissionMode.FULL_ACCESS
    ) is PermissionDecision.ASK


@pytest.mark.parametrize("command", ["ls ..", "cat /tmp/outside.txt", 'cd "$(pwd)" && ls'])
async def test_unattended_boundary_reason_reaches_events_and_result(
    tmp_path: Path, command: str
) -> None:
    """unattended 越界 ASK 立即拒绝且完整保留 workspace_boundary。"""
    result, events, manager = await _invoke(tmp_path, command)

    denied = next(event for event in events if isinstance(event, PermissionDeniedEvent))
    failed = next(event for event in events if isinstance(event, ToolCallFailedEvent))
    assert result.error_type == "permission_denied"
    assert result.content == (
        "Permission denied: command accesses outside the bound workspace. "
        "Use workspace-local paths or an available structured file tool."
    )
    assert manager.decision_reason("permission-reason") == "workspace_boundary"
    assert denied.reason == "workspace_boundary"
    assert failed.error_class == "permission_denied"
    assert failed.permission_reason == "workspace_boundary"
    assert not any(isinstance(event, PermissionRequestedEvent) for event in events)
    assert not any(isinstance(event, ToolCallStartedEvent) for event in events)


async def test_interactive_human_denial_keeps_explicit_reason(tmp_path: Path) -> None:
    """人工拒绝覆盖此前的 policy ASK 原因，仍向 Agent 表示用户拒绝。"""
    result, events, manager = await _invoke(
        tmp_path,
        "ls ..",
        interaction=PermissionInteraction.INTERACTIVE,
        respond="deny_once",
    )

    denied = next(event for event in events if isinstance(event, PermissionDeniedEvent))
    failed = next(event for event in events if isinstance(event, ToolCallFailedEvent))
    assert result.content == "Permission denied by user. You may not execute this command."
    assert manager.decision_reason("permission-reason") == "explicit"
    assert denied.reason == "explicit"
    assert failed.permission_reason == "explicit"
    assert not any(isinstance(event, ToolCallStartedEvent) for event in events)


async def test_timeout_and_cancellation_do_not_use_boundary_feedback(tmp_path: Path) -> None:
    """timeout 与 cancellation 继续使用各自的 transport 语义。"""
    timed_out, timeout_events, _ = await _invoke(
        tmp_path / "timeout",
        "ls ..",
        interaction=PermissionInteraction.INTERACTIVE,
        timeout_s=0.01,
    )
    timeout_failed = next(event for event in timeout_events if isinstance(event, ToolCallFailedEvent))
    assert timed_out.error_type == "permission_timeout"
    assert timed_out.content.startswith("Permission request expired")
    assert timeout_failed.permission_reason == "timeout"

    cancelled, cancelled_events, _ = await _invoke(
        tmp_path / "cancelled",
        "ls ..",
        interaction=PermissionInteraction.INTERACTIVE,
        cancel=True,
    )
    cancelled_failed = next(
        event for event in cancelled_events if isinstance(event, ToolCallFailedEvent)
    )
    assert cancelled.error_type == "permission_cancelled"
    assert cancelled.content.startswith("Permission request was cancelled")
    assert cancelled_failed.permission_reason == "cancelled"


async def test_baseline_policy_deny_keeps_policy_reason(tmp_path: Path) -> None:
    """基线危险命令仍是 policy deny，不被误标为 workspace boundary。"""
    result, events, manager = await _invoke(tmp_path, "rm -rf /")

    failed = next(event for event in events if isinstance(event, ToolCallFailedEvent))
    assert result.error_type == "permission_denied"
    assert result.content == "Permission denied by policy. You may not execute this command."
    assert manager.decision_reason("permission-reason") == "policy"
    assert failed.permission_reason == "policy"
    assert not any(isinstance(event, PermissionDeniedEvent) for event in events)
    assert not any(isinstance(event, ToolCallStartedEvent) for event in events)
