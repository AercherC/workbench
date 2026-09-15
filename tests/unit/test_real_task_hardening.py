"""真实 Agent 黑盒验收暴露问题的最小回归测试。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from kama_claude.core.actions.tracker import ActionSemanticsTracker
from kama_claude.core.bus.events import (
    RunFinishedEvent,
    RunStartedEvent,
    ToolCallFailedEvent,
    ToolCallFinishedEvent,
    ToolCallStartedEvent,
)
from kama_claude.core.config import KamaConfig
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.events.observer import Observer
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import AgentLoop
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.permissions.policy import PermissionMode
from kama_claude.core.runner import AgentRunner
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore
from kama_claude.core.task.plan_manager import PlanManager
from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.builtin.read_file import ReadFileTool
from kama_claude.core.tools.builtin.write_file import WriteFileTool
from kama_claude.core.tools.file_state import FileStateRegistry
from kama_claude.core.tools.invocation import invoke_tool
from kama_claude.core.tools.registry import ToolRegistry


# 收集事件总线中的事件对象，供边界回归断言
async def _collect(bus: EventBus) -> list[BaseModel]:
    events: list[BaseModel] = []

    async def _handler(event: BaseModel) -> None:
        events.append(event)

    bus.subscribe(_handler)
    return events


class _ProbeTool(BaseTool):
    """记录实际执行次数的无副作用测试工具。"""

    name = "probe"
    description = "test probe"
    input_schema: dict[str, object] = {"type": "object", "properties": {}}

    def __init__(self) -> None:
        self.calls = 0

    # 记录一次实际执行，验证最后一轮不会触发工具调用
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        self.calls += 1
        return ToolResult(content="probe ok")


class _BudgetProvider:
    """第一步允许工具，最后一步即使模型请求工具也返回可收尾响应。"""

    def __init__(self) -> None:
        self.schema_counts: list[int] = []
        self.systems: list[str | None] = []

    # 记录 runtime 是否在最后一轮隐藏工具 schema
    async def chat(
        self,
        messages: list[dict[str, object]],
        tool_schemas: list[dict[str, object]],
        bus: EventBus,
        run_id: str,
        *,
        step: int = 0,
        system: str | None = None,
    ) -> LlmResponse:
        self.schema_counts.append(len(tool_schemas))
        self.systems.append(system)
        if step == 1:
            return LlmResponse(
                stop_reason="tool_use",
                tool_calls=[ToolCallBlock(id="probe-1", name="probe", input={})],
            )
        return LlmResponse(
            stop_reason="tool_use",
            tool_calls=[ToolCallBlock(id="probe-final", name="probe", input={})],
        )


class _PlanProvider:
    """按 run id 创建计划并在下一 run 更新旧 task，模拟跨 run 连续性。"""

    def __init__(self) -> None:
        self.calls: dict[str, int] = {}

    # 为两个 run 返回一次规划调用，其余轮次正常结束
    async def chat(
        self,
        messages: list[dict[str, object]],
        tool_schemas: list[dict[str, object]],
        bus: EventBus,
        run_id: str,
        *,
        step: int = 0,
        system: str | None = None,
    ) -> LlmResponse:
        count = self.calls.get(run_id, 0) + 1
        self.calls[run_id] = count
        if run_id == "run-a" and count == 1:
            return LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="plan-create",
                        name="task_plan",
                        input={"tasks": [{"subject": "inspect code"}]},
                    )
                ],
            )
        if run_id == "run-b" and count == 1:
            return LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="plan-update",
                        name="task_update",
                        input={"task_id": 1, "status": "in_progress"},
                    )
                ],
            )
        return LlmResponse(stop_reason="end_turn", text="done")


class _FactProvider:
    """用一次真实结构化写入填充最终事实清单的 Provider。"""

    # 第一步写入工作区文件，后续轮次返回文本
    async def chat(
        self,
        messages: list[dict[str, object]],
        tool_schemas: list[dict[str, object]],
        bus: EventBus,
        run_id: str,
        *,
        step: int = 0,
        system: str | None = None,
    ) -> LlmResponse:
        if step == 1:
            return LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(
                        id="fact-write",
                        name="write_file",
                        input={"path": "result.txt", "content": "verified"},
                    )
                ],
            )
        return LlmResponse(stop_reason="end_turn", text="done")


# 功能：结构化写入在权限审批前拒绝 workspace 外目标，Full Access 也不能绕过边界
# 设计：直接走真实 invoke_tool 管线，检查外部文件未创建且没有 permission.requested 事件。
async def test_structured_write_boundary_precedes_permission(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside.txt"
    workspace.mkdir()
    bus = EventBus()
    events = await _collect(bus)
    manager = PermissionManager()
    manager.set_mode("s1", PermissionMode.FULL_ACCESS)
    registry = ToolRegistry()
    registry.register(WriteFileTool(workspace))

    result = await invoke_tool(
        registry,
        ToolCallBlock(
            id="write-outside", name="write_file", input={"path": str(outside), "content": "x"}
        ),
        bus,
        "run-1",
        permission_manager=manager,
        session_id="s1",
        workspace=workspace,
    )

    assert result.error_type == "workspace_boundary"
    assert not outside.exists()
    assert not any(getattr(event, "type", "") == "permission.requested" for event in events)


# 功能：Edit 的 read-before-edit 与非法目标在审批前失败，已读文件才进入正常审批
# 设计：用共享 FileStateRegistry 复现真实 read→edit 顺序，分别断言前置失败和 allow_once 后成功。
async def test_edit_preflight_runs_before_permission(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    path = workspace / "note.txt"
    path.write_text("old", encoding="utf-8")
    state = FileStateRegistry()
    bus = EventBus()
    events = await _collect(bus)
    registry = ToolRegistry()
    from kama_claude.core.tools.builtin.edit import EditTool

    registry.register(EditTool(workspace, state))
    manager = PermissionManager(timeout_s=0)
    unread = await invoke_tool(
        registry,
        ToolCallBlock(
            id="edit-unread",
            name="edit",
            input={"path": "note.txt", "old_string": "old", "new_string": "new"},
        ),
        bus,
        "run-1",
        permission_manager=manager,
        session_id="s1",
        workspace=workspace,
    )
    assert unread.error_type == "precondition"
    assert not any(getattr(event, "type", "") == "permission.requested" for event in events)

    await ReadFileTool(workspace, state).invoke({"path": "note.txt"})
    pending = asyncio.create_task(
        invoke_tool(
            registry,
            ToolCallBlock(
                id="edit-read",
                name="edit",
                input={"path": "note.txt", "old_string": "old", "new_string": "new"},
            ),
            bus,
            "run-1",
            permission_manager=manager,
            session_id="s1",
            workspace=workspace,
        )
    )
    await asyncio.sleep(0)
    assert any(getattr(event, "type", "") == "permission.requested" for event in events)
    assert manager.respond("edit-read", "allow_once").ok is True
    assert (await pending).is_error is False
    assert path.read_text(encoding="utf-8") == "new"


# 功能：达到最后一步时 runtime 隐藏工具并阻止模型误生成的 tool call
# 设计：Provider 故意在最终轮仍请求工具，断言此前工具可执行、最终 schema 变为 0 且 run 成功收尾。
async def test_final_step_forces_text_finalization() -> None:
    bus = EventBus()
    events = await _collect(bus)
    probe = _ProbeTool()
    registry = ToolRegistry()
    registry.register(probe)
    provider = _BudgetProvider()
    loop = AgentLoop(provider, registry, bus)
    context = ExecutionContext(run_id="run-1", goal="finish", max_steps=3)

    await loop.run(context)

    assert context.status == "success"
    assert probe.calls == 2
    assert provider.schema_counts == [1, 1, 0]
    assert provider.systems[2] is not None and "Final Turn" in provider.systems[2]
    assert sum(getattr(event, "type", "") == "tool.call_started" for event in events) == 2


# 功能：最终事实提示包含真实成功写入和控制拒绝，避免最终总结虚构失败动作已成功
# 设计：在预算进入最后三步时检查上下文备注，事实来自工具结果而非重新扫描 events.jsonl。
async def test_finalization_facts_are_injected_from_tool_results(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    bus = EventBus()
    registry = ToolRegistry()
    registry.register(WriteFileTool(workspace))
    provider = _FactProvider()
    loop = AgentLoop(provider, registry, bus)
    context = ExecutionContext(run_id="run-1", goal="write", max_steps=3)

    await loop.run(context)

    serialized = str(context.messages)
    assert "Runtime facts you must reconcile before answering" in serialized
    assert "Successful mutations" in serialized
    assert "write_file: " in serialized


# 功能：同一 session 的 Run B 可以读取和更新 Run A 创建的 active plan
# 设计：真实走 AgentRunner 与 SessionStore，断言计划落在 session 目录而非某个 run 目录。
async def test_plan_is_session_scoped_across_runs(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "sessions")
    session = Session(
        id="sess-1",
        mode="chat",
        status="active",
        title="test",
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )
    store.write_meta(session)
    provider = _PlanProvider()
    runner = AgentRunner(KamaConfig(), provider=provider, runs_dir=tmp_path / "runs")

    first = await runner.run_and_capture(
        "create plan", run_id="run-a", session=session, store=store
    )
    second = await runner.run_and_capture(
        "continue plan", run_id="run-b", session=session, store=store
    )

    plan_path = store.session_dir(session.id) / ".tasks" / "plan.json"
    plan = PlanManager(store.session_dir(session.id) / ".tasks").get_task(1)
    assert first.status == "success"
    assert second.status == "success"
    assert plan_path.is_file()
    assert plan is not None and plan.status == "in_progress"
    assert not (store.runs_dir(session.id) / "run-a" / ".tasks" / "plan.json").exists()


# 功能：权限拒绝单独计数且不触发执行失败链或 recovery_success
# 设计：Tracker 与 Observer 各走一次拒绝→成功序列，锁定控制面结果不会伪装成执行恢复。
async def test_control_denial_is_not_execution_failure() -> None:
    tracker = ActionSemanticsTracker()
    tracker.on_tool_started("bash", {"command": "cat /tmp/x"}, "deny")
    tracker.on_tool_finished("deny", ok=False, error_class="permission_denied")
    assert tracker.strict_failure_streak() == 0
    assert tracker.snapshot().total_failures == 0
    assert tracker.snapshot().control_denials == 1

    observer = Observer(EventBus())
    observer.observe(RunStartedEvent(run_id="run-1", goal="g", ts="t"))
    observer.observe(
        ToolCallStartedEvent(
            run_id="run-1",
            tool_use_id="deny",
            tool_name="bash",
            params={"command": "cat /tmp/x"},
            ts="t",
        )
    )
    assert observer.observe(
        ToolCallFailedEvent(
            run_id="run-1",
            tool_use_id="deny",
            tool_name="bash",
            error_class="permission_denied",
            error_message="denied",
            elapsed_ms=1,
            ts="t",
        )
    ) == []
    assert observer.observe(
        ToolCallFinishedEvent(
            run_id="run-1", tool_use_id="ok", tool_name="bash", elapsed_ms=1, output="ok", ts="t"
        )
    ) == []
    assert observer.observe(RunFinishedEvent(run_id="run-1", status="success", steps=2, ts="t")) == []
