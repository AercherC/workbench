"""锁定实际执行的事件边界，并用虚拟时钟隔离审批和重试耗时。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from kama_claude.core.bus.events import (
    PermissionRequestedEvent,
    ToolCallFailedEvent,
    ToolCallFinishedEvent,
    ToolCallStartedEvent,
)
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import ToolCallBlock
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.permissions.policy import (
    PermissionDecision,
    PermissionInteraction,
    PermissionMode,
    ToolPolicy,
)
from kama_claude.core.run_state import ExecutionPhase
from kama_claude.core.tools import invocation
from kama_claude.core.tools.base import BaseTool, ToolPreflightResult, ToolResult
from kama_claude.core.tools.builtin.write_file import WriteFileTool
from kama_claude.core.tools.errors import RateLimitedError
from kama_claude.core.tools.registry import ToolRegistry


class _Clock:
    """仅替换 invocation 的时钟引用，避免改变 asyncio 的调度时钟。"""

    now = 0.0

    def monotonic(self) -> float:
        """返回由测试阶段显式推进的秒数。"""
        return self.now


class _Params(BaseModel):
    """保留真实 Bash 权限策略需要的命令字段。"""

    command: str


class _ProbeTool(BaseTool):
    """使用 Bash 权限策略的无副作用工具，记录真正进入实现的次数。"""

    name = "bash"
    description = "lifecycle probe"
    input_schema: dict[str, object] = {"type": "object"}
    params_model = _Params

    def __init__(self, clock: _Clock, events: list[BaseModel], outcome: str = "ok") -> None:
        self.clock = clock
        self.events = events
        self.outcome = outcome
        self.calls = 0

    def preflight(self, params: dict[str, object]) -> ToolPreflightResult:
        """模拟前置检查开销；此时不应已发布 started。"""
        assert not any(isinstance(event, ToolCallStartedEvent) for event in self.events)
        self.clock.now += 0.25
        return ToolPreflightResult()

    async def invoke(self, params: dict[str, object]) -> ToolResult:
        """实现入口必须已看到唯一 started；执行耗时使用可精确表示的二进制小数。"""
        assert sum(isinstance(event, ToolCallStartedEvent) for event in self.events) == 1
        self.calls += 1
        self.clock.now += 0.015625
        if self.outcome == "throws":
            raise RuntimeError("execution failed")
        if self.outcome == "timeout":
            raise TimeoutError
        if self.outcome == "error_result":
            return ToolResult(content="failed", is_error=True, error_type="runtime_error")
        if self.outcome == "retry" and self.calls == 1:
            raise RateLimitedError("try again")
        return ToolResult(content="ok")


@pytest.mark.parametrize(
    ("scenario", "expected_types", "error_class", "calls"),
    [
        ("unknown", ["tool.call_failed"], "runtime_error", 0),
        ("schema", ["tool.call_failed"], "schema_error", 0),
        ("deny", ["permission.requested", "permission.denied", "tool.call_failed"], "permission_denied", 0),
        ("unattended", ["permission.denied", "tool.call_failed"], "permission_denied", 0),
        ("policy_deny", ["tool.call_failed"], "permission_denied", 0),
        ("allow", ["permission.requested", "permission.granted", "tool.call_started", "tool.call_finished"], None, 1),
        ("full_access", ["tool.call_started", "tool.call_finished"], None, 1),
        ("direct_allow", ["tool.call_started", "tool.call_finished"], None, 1),
        ("no_manager", ["tool.call_started", "tool.call_finished"], None, 1),
        ("throws", ["permission.requested", "permission.granted", "tool.call_started", "tool.call_failed"], "runtime_error", 1),
        ("timeout", ["permission.requested", "permission.granted", "tool.call_started", "tool.call_failed"], "timeout", 1),
        ("error_result", ["permission.requested", "permission.granted", "tool.call_started", "tool.call_failed"], "runtime_error", 1),
        ("retry", ["permission.requested", "permission.granted", "tool.call_started", "tool.call_failed", "tool.call_finished"], None, 2),
    ],
)
async def test_execution_lifecycle_and_elapsed(
    scenario: str,
    expected_types: list[str],
    error_class: str | None,
    calls: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """覆盖 LIFE-1/2/4～8；500 ms 审批和前置开销不得混入 15 ms 执行耗时。"""
    clock = _Clock()
    monkeypatch.setattr(invocation, "time", clock)

    async def backoff(delay: float) -> None:
        """推进退避时间而不真实等待，验证重试仍只计各次实际执行。"""
        clock.now += delay

    monkeypatch.setattr(
        invocation, "asyncio",
        SimpleNamespace(wait_for=invocation.asyncio.wait_for, sleep=backoff),
    )
    bus = EventBus()
    events: list[BaseModel] = []
    manager = PermissionManager(timeout_s=0)
    if scenario == "full_access":
        manager.set_mode("s1", PermissionMode.FULL_ACCESS)
    elif scenario == "unattended":
        manager.set_interaction("s1", PermissionInteraction.UNATTENDED)
    elif scenario in ("direct_allow", "policy_deny"):
        decision = PermissionDecision.ALLOW if scenario == "direct_allow" else PermissionDecision.DENY
        manager = PermissionManager(policies={"bash": ToolPolicy(default=decision)})

    async def collect(event: BaseModel) -> None:
        """模拟交互式回复及事件处理开销，无网络和真实 sleep。"""
        events.append(event)
        clock.now += 0.25
        if isinstance(event, PermissionRequestedEvent):
            clock.now += 0.5
            manager.respond(event.tool_use_id, "deny_once" if scenario == "deny" else "allow_once")

    async def save_phase(phase: ExecutionPhase) -> None:
        """阶段持久化耗时也位于工具实现之外。"""
        clock.now += 0.25

    bus.subscribe(collect)
    tool = _ProbeTool(clock, events, scenario)
    registry = ToolRegistry()
    if scenario != "unknown":
        registry.register(tool)
    result = await invocation.invoke_tool(
        registry,
        ToolCallBlock(id="u1", name="bash", input={} if scenario == "schema" else {"command": "echo lifecycle"}),
        bus,
        "run-1",
        permission_manager=None if scenario == "no_manager" else manager,
        session_id="s1",
        execution_phase_callback=save_phase,
    )

    assert [getattr(event, "type") for event in events] == expected_types
    assert result.error_type == error_class
    assert result.is_error == (error_class is not None)
    assert tool.calls == calls
    assert manager.pending_requests() == []
    for event in events:
        if isinstance(event, (ToolCallFinishedEvent, ToolCallFailedEvent)):
            assert event.elapsed_ms == (15 if calls else 0)
    if scenario == "retry":
        assert [event.attempt for event in events if isinstance(event, ToolCallFailedEvent)] == [1]


async def test_workspace_preflight_fails_without_started(tmp_path: Path) -> None:
    """LIFE-3：真实结构化写越界在审批前失败，既不启动实现也不创建文件。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    registry = ToolRegistry()
    registry.register(WriteFileTool(workspace))
    manager = PermissionManager()
    manager.set_mode("s1", PermissionMode.FULL_ACCESS)
    bus = EventBus()
    events: list[BaseModel] = []

    async def collect(event: BaseModel) -> None:
        """收集完整事件顺序，以确认失败之前没有 started 或权限请求。"""
        events.append(event)

    bus.subscribe(collect)
    result = await invocation.invoke_tool(
        registry,
        ToolCallBlock(id="u1", name="write_file", input={"path": str(outside), "content": "x"}),
        bus,
        "run-1",
        permission_manager=manager,
        session_id="s1",
        workspace=workspace,
    )

    assert result.error_type == "workspace_boundary"
    assert len(events) == 1
    assert isinstance(events[0], ToolCallFailedEvent)
    assert events[0].error_class == "workspace_boundary"
    assert events[0].elapsed_ms == 0
    assert not outside.exists()
    assert manager.pending_requests() == []
