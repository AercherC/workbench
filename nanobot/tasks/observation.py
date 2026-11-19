"""在线指标 hook：只导出字段投影，不保存第二份 prompt、工具正文或本地队列。"""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Generator, cast

from nanobot.agent.hook import AgentHook, AgentHookContext, AgentRunHookContext
from nanobot.providers.base import ToolCallRequest
from nanobot.tasks.results import TaskToolResult

_PROJECTED_EXPORT: ContextVar[bool] = ContextVar("task_projected_export", default=False)
_TASK_TOOLS = frozenset({"read_file", "write_file", "edit_file", "list_dir", "exec", "verify", "submit_candidate"})


def mask_provider_body(*, data: Any, **kwargs: Any) -> Any:
    """只改变受控任务的出口，不改变普通聊天原有追踪内容配置。"""
    return redact_body(data=data, **kwargs) if _PROJECTED_EXPORT.get() else data


def redact_body(*, data: Any, **_kwargs: Any) -> Any:
    """SDK 同时遮罩正文和 metadata；仅保留固定指标字段，正文一律丢弃。"""
    if not isinstance(data, dict):
        return "[redacted]"
    result: dict[str, Any] = {}
    # JSON/SDK 动态映射只在出口归一化；逐字段检查后才允许透传。
    for key, value in cast(dict[object, Any], data).items():
        if not isinstance(key, str):
            continue
        if key in {"counts", "usage"} and isinstance(value, dict):
            result[key] = redact_body(data=value)
        elif key in {"project_id", "task_id", "run_id", "tool_call_id", "delivery_id", "candidate_digest"}:
            if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{24,64}", value):
                result[key] = value
        elif key == "session_id" and isinstance(value, str) and re.fullmatch(r"task:[0-9a-f]{32}", value):
            result[key] = value
        elif key in {"status", "outcome", "reason", "tool", "stop_reason", "observation", "usage_source"}:
            if isinstance(value, str) and value in _TASK_TOOLS | {"success", "failure", "denied", "cancelled", "unknown", "paused", "interrupted",
                         "applied", "passed", "tests_failed", "validation_materials_changed", "policy_or_arguments", "timeout", "nonzero_exit",
                         "tool_error", "unsupported", "verified", "verification_failed", "not_submitted", "round_limit", "time_limit",
                         "completed", "max_iterations", "disabled", "unconfirmed", "queued_unconfirmed", "unavailable",
                         "backend_error", "target_changed", "estimated", "reported"}:
                result[key] = value
        elif key in {"tool_calls", "success", "failure", "denied", "cancelled", "unknown", "success_rate",
                     "duration_seconds", "passed", "input_tokens", "output_tokens", "total_tokens", "reported_tokens",
                     "estimated_tokens", "cache_read_tokens", "cache_write_tokens", "generation_ms", "request_count"}:
            if value is None or isinstance(value, (int, float, bool)):
                result[key] = value
        elif key == "model" and isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_./:-]{1,120}", value):
            result[key] = value
        elif key == "usage" and value is None:
            result[key] = None
    return result


class Observation:
    """可选 Langfuse 出口；queued 表示 SDK 接收，绝不冒充平台已读回。"""

    def __init__(self) -> None:
        self.client: Any = None
        self.status = "disabled"
        # 必须显式给出地址，禁止依赖 SDK 的默认云出口。
        if not all(os.environ.get(key) for key in (
            "LANGFUSE_BASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"
        )):
            return
        try:
            from langfuse import Langfuse
            # 在 Provider instrumentation 首次取共享 client 前安装正文屏蔽。
            self.client = Langfuse(mask=mask_provider_body)
            self.status = "unconfirmed"
        except Exception:
            self.status = "unavailable"

    @contextmanager
    def scope(self, identity: dict[str, str]) -> Generator[None]:
        """复用 Provider 已有 generation，以父 span 关联；不再累计模型 tokens。"""
        from contextlib import ExitStack
        stack = ExitStack()
        token = _PROJECTED_EXPORT.set(True)
        try:
            if self.client is not None:
                from langfuse import propagate_attributes
                stack.enter_context(self.client.start_as_current_observation(name="repository-task", metadata=identity))
                stack.enter_context(propagate_attributes(session_id=identity["session_id"], metadata=identity))
        except Exception:
            try:
                stack.close()
            except Exception:
                pass
            stack = ExitStack()
            self.status = "unavailable"
        try:
            yield
        finally:
            try:
                stack.close()
            except Exception:
                self.status = "unavailable"
            finally:
                _PROJECTED_EXPORT.reset(token)

    def event(self, name: str, metadata: dict[str, Any]) -> None:
        """只发送 Host 生成的指标字段；出口异常不能触发业务重试。"""
        if self.client is None:
            return
        try:
            # 手动验证与批准可在模型 scope 结束后发生；所有 Host 事件在出口统一投影。
            span = self.client.start_observation(name=name, metadata=redact_body(data=metadata))
            try:
                # 原生 score 可直接按均值展示工具成功率；验证、应用使用不同分母与名称。
                if name == "task-tool":
                    span.score(name="tool_execution_success", value=float(metadata.get("status") == "success"), data_type="NUMERIC")
                elif name == "task-verification":
                    span.score(name="candidate_verified", value=float(metadata.get("passed") is True), data_type="NUMERIC")
                elif name == "task-delivery":
                    span.score(name="delivery_applied", value=float(metadata.get("outcome") == "applied"), data_type="NUMERIC")
            finally:
                span.end()
            self.status = "queued_unconfirmed"
        except Exception:
            self.status = "unavailable"


# 启动时先安装共享脱敏策略；任务不自行读取平台服务目录或认证配置。
OBSERVATION = Observation()


class TaskMetrics(AgentHook):
    """分母是 Runner 接受的模型逻辑调用；同轮同 ID 去重，网络重试不进入分母。"""

    def __init__(self, observation: Observation, identity: dict[str, str]):
        super().__init__()
        self.observation, self.identity = observation, identity
        self.calls: dict[tuple[int, str], dict[str, Any]] = {}
        self.finished: set[tuple[int, str]] = set()
        self.started = time.monotonic()

    async def before_execute_tools(self, context: AgentHookContext) -> None:
        """分派前记未知，包含注册表拒绝与尚未开始就取消的调用。"""
        for call in context.tool_calls:
            self.calls.setdefault((context.iteration, call.id), {
                "tool": call.name if call.name in _TASK_TOOLS else "unsupported",
                "status": "unknown", "started": time.monotonic(),
                "tool_call_id": hashlib.sha256(call.id.encode()).hexdigest()[:24],
            })

    def finish(self, context: AgentHookContext, call: ToolCallRequest, status: str, reason: str = "") -> None:
        """同一调用只结算一次，允许 finally 为未返回的调用补取消或未知。"""
        key = (context.iteration, call.id)
        row = self.calls[key]
        if key in self.finished:
            return
        self.finished.add(key)
        row.update(status=status, reason=reason, duration_seconds=time.monotonic() - row["started"])
        self.observation.event("task-tool", {**self.identity, **{k: v for k, v in row.items() if k != "started"}})

    async def after_execute_tool(self, context: AgentHookContext, tool_call: ToolCallRequest,
                                 tool: Any, params: Any, result: Any) -> None:
        """工具正常结果只说明工具执行成功，不代表验证或交付成功。"""
        self.finish(context, tool_call, "success")

    async def on_execute_tool_error(self, context: AgentHookContext, tool_call: ToolCallRequest,
                                    tool: Any, params: Any, error: Any) -> None:
        """普通非零退出与策略拒绝分开统计。"""
        if isinstance(error, BaseException):
            # 后端抛异常时可能已执行副作用但丢失回包，不能记为确定的执行失败。
            self.finish(context, tool_call, "unknown", "backend_error")
            return
        if isinstance(error, TaskToolResult):
            self.finish(context, tool_call, error.status, error.reason)
        else:
            self.finish(context, tool_call, "failure", "tool_error")

    async def after_iteration(self, context: AgentHookContext) -> None:
        """注册表参数/未知工具拒绝早于单工具 hook，在本轮结果处补记。"""
        for call, _result in zip(context.tool_calls, context.tool_results):
            if (context.iteration, call.id) not in self.finished:
                self.finish(context, call, "denied", "policy_or_arguments")

    async def on_finally(self, context: AgentRunHookContext) -> None:
        """未收到执行结果保留未知；明确取消单列，不推断副作用没有发生。"""
        cancelled = context.stop_reason == "cancelled" or isinstance(context.exception, asyncio.CancelledError)
        for key, row in self.calls.items():
            if key not in self.finished:
                self.finished.add(key)
                row["status"] = "cancelled" if cancelled else "unknown"
                self.observation.event("task-tool", {**self.identity, **{k: v for k, v in row.items() if k != "started"}})

    def summary(self) -> dict[str, Any]:
        """成功率以全部逻辑调用为分母，零调用为 N/A；本地只留聚合最小结果。"""
        counts = {name: sum(row["status"] == name for row in self.calls.values())
                  for name in ("success", "failure", "denied", "cancelled", "unknown")}
        total = len(self.calls)
        return {"tool_calls": total, "counts": counts,
                "success_rate": counts["success"] / total if total else None,
                "duration_seconds": time.monotonic() - self.started,
                "observation": self.observation.status}
