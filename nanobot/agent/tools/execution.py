"""Execute tool calls and turn their outcomes into model observations."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from functools import cache
from typing import Any, cast

from loguru import logger

from nanobot.agent.hook import AgentHook, AgentHookContext
from nanobot.agent.tools.context import tool_log_content_allowed
from nanobot.agent.tools.exec_session import CompletedExecResult
from nanobot.agent.tools.file_state import file_read_context
from nanobot.agent.tools.registry import ToolRegistry, is_tool_error_result, with_tool_error_hint
from nanobot.providers.base import ToolCallRequest
from nanobot.utils.runtime import (
    repeated_external_lookup_error,
    repeated_workspace_violation_error,
)

# SSRF is a hard security block at the tool boundary, but the agent turn
# should recover conversationally instead of aborting the runtime.
_SSRF_MARKERS: tuple[str, ...] = (
    "internal/private url detected",
    "private/internal address",
    "private address",
)
_SSRF_BOUNDARY_NOTE = (
    "This is a non-bypassable security boundary. Stop trying to access "
    "private/internal URLs. Do not retry with curl, wget, encoded IPs, "
    "alternate DNS, redirects, proxies, or another tool. Ask the user for "
    "local files, logs, screenshots, or an explicit safe public URL instead. "
    "If the user explicitly trusts this private URL, ask them to whitelist "
    "the exact IP/CIDR via tools.ssrfWhitelist."
)
# Non-SSRF boundary markers returned to the model as recoverable tool errors.
_WORKSPACE_VIOLATION_MARKERS: tuple[str, ...] = (
    "outside the configured workspace",
    "outside allowed directory",
    "working_dir is outside",
    "working_dir could not be resolved",
    "path outside working dir",
    "path traversal detected",
)


class RepeatedToolFailure:
    """同一请求内拦截重复错误，并提醒连续无变化的命令结果。"""

    def __init__(self) -> None:
        self._previous: tuple[str, str, object] | None = None
        self._count = 0
        self._blocked: tuple[str, str] | None = None

    @staticmethod
    def _action(call: ToolCallRequest) -> tuple[str, str]:
        return call.name, json.dumps(call.arguments, sort_keys=True, ensure_ascii=False)

    def blocks(self, call: ToolCallRequest) -> bool:
        """只拒绝已连续失败的同一调用，保留同批的其他诊断和修复动作。"""
        return self._blocked is not None and self._action(call) == self._blocked

    def observe(self, call: ToolCallRequest, result: Any, event: dict[str, str]) -> Any:
        """根据工具观察更新连续失败；跳过的调用不产生新的失败样本。"""
        if event.get("status") == "skipped":
            return result
        if self._blocked is not None:
            if event.get("status") != "ok" or call.name in _PLAN_TOOLS:
                return result
            self._blocked = self._previous = None
            self._count = 0
        failed = event.get("status") == "error"
        completed_exec = isinstance(result, CompletedExecResult)
        if not failed and not completed_exec:
            self._previous = None
            self._count = 0
            return result
        action = self._action(call)
        outcome = (*action, result.outcome if completed_exec else str(result))
        self._count = self._count + 1 if outcome == self._previous else 1
        self._previous = outcome
        if self._count < 3:
            return result
        if not failed:
            # 前两份结果留作证据，后续只传简短预览与退出码以节省送模上下文。
            preview = f"[Same command output as the preceding call. Exit code: {result.outcome[0]}]"
            if self._count == 3:
                preview += (
                    "\n\nThis command has returned the same output and exit code three times. "
                    "Use that evidence to update the current plan and choose a different next action."
                )
            return preview
        self._blocked = action
        return (
            f"{result}\n\nThis exact tool call has returned the same error three times. "
            "Change the approach or report the blocker and remaining work. "
            "An identical retry will be skipped until a different action succeeds."
        )


_PLAN_TOOLS = frozenset({"update_plan", "create_goal", "update_goal"})


@dataclass
class ToolExecutionState:
    """单个用户请求的工具统计和失败计数，仅随内部续跑传递。"""

    repeated_failure: RepeatedToolFailure = field(default_factory=RepeatedToolFailure)
    proposed: int = 0
    dispatched: int = 0
    succeeded: int = 0
    failed: int = 0
    blocked: int = 0

    def summary(self) -> dict[str, int | float | None]:
        """注册表拒绝与熔断分别记录，异常丢回包归为结果未知。"""
        return {
            "proposed": self.proposed,
            "dispatched": self.dispatched,
            "succeeded": self.succeeded,
            "failed": self.failed,
            "blocked": self.blocked,
            "not_dispatched": self.proposed - self.dispatched - self.blocked,
            "unknown": self.dispatched - self.succeeded - self.failed,
            "success_rate": self.succeeded / self.dispatched if self.dispatched else None,
        }


async def execute_tool_calls(
    tools: ToolRegistry,
    tool_calls: list[ToolCallRequest],
    *,
    concurrent: bool,
    external_lookup_counts: dict[str, int],
    workspace_violation_counts: dict[str, int],
    hook: AgentHook,
    context: AgentHookContext,
    model_messages: list[dict[str, Any]] | None = None,
    compacted_tool_results: set[str] | None = None,
    execution_state: ToolExecutionState | None = None,
) -> tuple[list[Any], list[dict[str, str]]]:
    """Execute one model response's tool calls in stable result order."""
    if execution_state is not None:
        # 模型提议与实际派发分别计数，计划工具不计入业务指标。
        execution_state.proposed += sum(call.name not in _PLAN_TOOLS for call in tool_calls)

    @cache
    def read_results() -> dict[str, str]:
        """Index once, on the first read-dedup check in this batch."""
        return {
            message["tool_call_id"]: message["content"]
            for message in model_messages or []
            if message.get("role") == "tool"
            and isinstance(message.get("tool_call_id"), str)
            and isinstance(message.get("content"), str)
            and message["tool_call_id"] not in (compacted_tool_results or ())
        }
    tool_results: list[tuple[Any, dict[str, str]]] = []
    for batch in _partition_tool_batches(tools, tool_calls, concurrent=concurrent):
        if concurrent and len(batch) > 1:
            batch_results = await asyncio.gather(*(
                _execute_tool_call(
                    tools,
                    tool_call,
                    external_lookup_counts,
                    workspace_violation_counts,
                    hook,
                    context,
                    read_results,
                    execution_state,
                )
                for tool_call in batch
            ))
            tool_results.extend(batch_results)
        else:
            for tool_call in batch:
                result = await _execute_tool_call(
                    tools,
                    tool_call,
                    external_lookup_counts,
                    workspace_violation_counts,
                    hook,
                    context,
                    read_results,
                    execution_state,
                )
                tool_results.append(result)

    results = [result for result, _event in tool_results]
    events = [event for _result, event in tool_results]
    return results, events


async def _execute_tool_call(
    tools: ToolRegistry,
    tool_call: ToolCallRequest,
    external_lookup_counts: dict[str, int],
    workspace_violation_counts: dict[str, int],
    hook: AgentHook,
    context: AgentHookContext,
    read_results: Callable[[], dict[str, str]],
    execution_state: ToolExecutionState | None,
) -> tuple[Any, dict[str, str]]:
    counters = execution_state if tool_call.name not in _PLAN_TOOLS else None
    if execution_state is not None and execution_state.repeated_failure.blocks(tool_call):
        if counters is not None:
            counters.blocked += 1
        detail = "identical retry skipped after repeated errors"
        return with_tool_error_hint(
            "Error: identical retry skipped after repeated errors. "
            "Use a different diagnostic or repair action, or report what is blocked."
        ), {"name": tool_call.name, "status": "skipped", "detail": detail}

    lookup_error = repeated_external_lookup_error(
        tool_call.name,
        tool_call.arguments,
        external_lookup_counts,
    )
    if lookup_error:
        event = {
            "name": tool_call.name,
            "status": "error",
            "detail": "repeated external lookup blocked",
        }
        return with_tool_error_hint(lookup_error), event

    prepare_call = cast(
        Callable[[str, Any], object] | None,
        getattr(tools, "prepare_call", None),
    )
    tool, params, prep_error = None, tool_call.arguments, None
    if callable(prepare_call):
        prepared = prepare_call(tool_call.name, tool_call.arguments)
        if isinstance(prepared, tuple):
            prepared_tuple = cast(tuple[object, ...], prepared)
            if len(prepared_tuple) == 3:
                tool, params, prep_error = cast(tuple[Any, Any, str | None], prepared_tuple)
    if prep_error:
        payload = with_tool_error_hint(prep_error)
        event = {
            "name": tool_call.name,
            "status": "error",
            "detail": prep_error.split(": ", 1)[-1][:120],
        }
        handled = _classify_violation(
            raw_text=prep_error,
            soft_payload=payload,
            event=event,
            tool_call=tool_call,
            workspace_violation_counts=workspace_violation_counts,
        )
        if handled is not None:
            return handled
        return payload, event

    await hook.before_execute_tool(context, tool_call, tool, params)
    if counters is not None:
        counters.dispatched += 1
    try:
        with (
            file_read_context(tool_call.id, read_results)
            if tool_call.name == "read_file" else nullcontext()
        ):
            if tool is not None:
                result = await tool.execute(**params)
            else:
                result = await tools.execute(tool_call.name, params)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        await hook.on_execute_tool_error(context, tool_call, tool, params, exc)
        event = {
            "name": tool_call.name,
            "status": "error",
            "detail": str(exc),
        }
        payload = with_tool_error_hint(f"Error: {type(exc).__name__}: {exc}")
        handled = _classify_violation(
            raw_text=str(exc),
            soft_payload=payload,
            event=event,
            tool_call=tool_call,
            workspace_violation_counts=workspace_violation_counts,
        )
        if handled is not None:
            return handled
        return payload, event

    if is_tool_error_result(result):
        if counters is not None:
            counters.failed += 1
        await hook.on_execute_tool_error(context, tool_call, tool, params, result)
        payload = with_tool_error_hint(result)
        event = {
            "name": tool_call.name,
            "status": "error",
            "detail": result.replace("\n", " ").strip()[:120],
        }
        handled = _classify_violation(
            raw_text=result,
            soft_payload=payload,
            event=event,
            tool_call=tool_call,
            workspace_violation_counts=workspace_violation_counts,
        )
        if handled is not None:
            return handled
        return payload, event

    if counters is not None:
        counters.succeeded += 1
    await hook.after_execute_tool(context, tool_call, tool, params, result)

    detail = "" if result is None else str(result)
    detail = detail.replace("\n", " ").strip()
    if not detail:
        detail = "(empty)"
    elif len(detail) > 120:
        detail = detail[:120] + "..."
    return result, {"name": tool_call.name, "status": "ok", "detail": detail}


def is_ssrf_violation(text: str) -> bool:
    """Return whether a tool error describes a blocked private-network request."""
    if not text:
        return False
    lowered = text.lower()
    return any(marker in lowered for marker in _SSRF_MARKERS)


def _is_workspace_violation(text: str) -> bool:
    """Return whether text describes any workspace or network boundary rejection."""
    if not text:
        return False
    lowered = text.lower()
    if is_ssrf_violation(lowered):
        return True
    return any(marker in lowered for marker in _WORKSPACE_VIOLATION_MARKERS)


def _classify_violation(
    *,
    raw_text: str,
    soft_payload: str,
    event: dict[str, str],
    tool_call: ToolCallRequest,
    workspace_violation_counts: dict[str, int],
) -> tuple[Any, dict[str, str]] | None:
    if is_ssrf_violation(raw_text):
        logger.warning(
            "Tool {} blocked by SSRF guard; returning non-retryable tool error: {}",
            tool_call.name,
            raw_text.replace("\n", " ").strip()[:200]
            if tool_log_content_allowed() else "[content hidden]",
        )
        event["detail"] = _event_detail("ssrf_violation: ", raw_text)
        return _ssrf_soft_payload(raw_text), event

    if _is_workspace_violation(raw_text):
        escalation = repeated_workspace_violation_error(
            tool_call.name,
            tool_call.arguments,
            workspace_violation_counts,
        )
        event["detail"] = _event_detail("workspace_violation: ", raw_text)
        if escalation is not None:
            logger.warning(
                "Tool {} hit workspace boundary repeatedly; escalating hint",
                tool_call.name,
            )
            event["detail"] = _event_detail(
                "workspace_violation_escalated: ",
                raw_text,
            )
            return escalation, event
        return soft_payload, event

    return None


def _ssrf_soft_payload(raw_text: str) -> str:
    text = raw_text.strip() or "Error: request blocked by SSRF guard"
    return f"{text}\n\n{_SSRF_BOUNDARY_NOTE}"


def _event_detail(prefix: str, text: str, limit: int = 160) -> str:
    return (prefix + text.replace("\n", " ").strip())[:limit]


def _partition_tool_batches(
    tools: ToolRegistry,
    tool_calls: list[ToolCallRequest],
    *,
    concurrent: bool,
) -> list[list[ToolCallRequest]]:
    if not concurrent:
        return [[tool_call] for tool_call in tool_calls]

    batches: list[list[ToolCallRequest]] = []
    current: list[ToolCallRequest] = []
    for tool_call in tool_calls:
        get_tool = cast(Callable[[str], Any] | None, getattr(tools, "get", None))
        tool = get_tool(tool_call.name) if callable(get_tool) else None
        can_batch = bool(tool and tool.concurrency_safe)
        if can_batch:
            current.append(tool_call)
            continue
        if current:
            batches.append(current)
            current = []
        batches.append([tool_call])
    if current:
        batches.append(current)
    return batches
