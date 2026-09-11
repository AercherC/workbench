"""
Planning State（Phase 2）单元测试。

职责：验证 PlanState 模型、状态机、依赖规则、持久化、事件发布、渲染与工具集成，
防止 Planning State 从"工具层能力"升级为"运行时可信状态"后回归。
架构位置：位于测试层，不参与生产运行。
主要流程：直接构造 PlanManager/工具/AgentLoop，断言状态、落盘内容、事件序列与提示词注入。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import AgentLoop
from kama_claude.core.task.plan_manager import PlanManager
from kama_claude.core.task.plan_model import (
    PlanState,
    Task,
    TaskSpec,
    validate_transition,
)
from kama_claude.core.tools.builtin.task_get import TaskGetTool
from kama_claude.core.tools.builtin.task_list import TaskListTool
from kama_claude.core.tools.builtin.task_plan import TaskPlanTool
from kama_claude.core.tools.builtin.task_update import TaskUpdateTool
from kama_claude.core.tools.registry import ToolRegistry

# --- helpers -----------------------------------------------------------------


def _specs(*subjects: str) -> list[TaskSpec]:
    return [TaskSpec(subject=s) for s in subjects]


async def _collect(bus: EventBus) -> list[BaseModel]:
    collected: list[BaseModel] = []

    async def _h(event: BaseModel) -> None:
        collected.append(event)

    bus.subscribe(_h)
    return collected


def _event_types(events: list[BaseModel]) -> list[str]:
    return [getattr(e, "type", type(e).__name__) for e in events]


def _write_corrupted(plan_dir: Path) -> None:
    plan_dir.mkdir(parents=True, exist_ok=True)
    (plan_dir / "plan.json").write_text("{not valid json", encoding="utf-8")


# --- 1. 模型序列化 -------------------------------------------------------------


# 功能：PlanState/Task 往返序列化保持全部字段
def test_model_roundtrip() -> None:
    task = Task(
        id=2,
        subject="fix parser",
        description="details",
        status="in_progress",
        depends_on=[1],
        completion_criteria="tests pass",
        result="partial",
        created_at="c",
        started_at="s",
        completed_at="",
        updated_at="u",
    )
    plan = PlanState(version=3, status="active", current_task_id=2, tasks=[task])
    restored = PlanState.from_dict(plan.to_dict())
    assert restored == plan


# 功能：缺失字段按默认值兼容（旧数据/截断数据不炸）
def test_model_missing_fields_compat() -> None:
    task = Task.from_dict({"id": 1})
    assert task.subject == ""
    assert task.status == "pending"
    assert task.depends_on == []
    plan = PlanState.from_dict({"version": 2, "tasks": [{"id": 1, "subject": "a"}]})
    assert plan.status == "active"
    assert plan.current_task_id is None
    assert plan.tasks[0].id == 1


# 功能：旧版 task_N.json 的 blocked_by 字段名被读入 depends_on
def test_model_accepts_legacy_blocked_by() -> None:
    task = Task.from_dict({"id": 1, "subject": "a", "blocked_by": [2, 3]})
    assert task.depends_on == [2, 3]


# --- 2. 状态机 ----------------------------------------------------------------


# 功能：合法迁移放行（含 pending→completed 直达）
def test_state_machine_allows_forward_transitions() -> None:
    validate_transition("pending", "in_progress")
    validate_transition("in_progress", "completed")
    validate_transition("pending", "completed")
    validate_transition("in_progress", "pending")  # 回退允许


# 功能：completed 为终态，任何离开它的迁移都被拒绝
def test_state_machine_rejects_leaving_completed() -> None:
    with pytest.raises(ValueError, match="terminal"):
        validate_transition("completed", "pending")
    with pytest.raises(ValueError, match="terminal"):
        validate_transition("completed", "in_progress")


# 功能：manager 层拒绝 completed→pending 的迁移
async def test_manager_rejects_completed_to_pending(tmp_path: Path) -> None:
    mgr = PlanManager(tmp_path)
    await mgr.create_plan(_specs("a"))
    await mgr.update_task(1, status="completed")
    with pytest.raises(ValueError, match="terminal"):
        await mgr.update_task(1, status="pending")


# --- 3. 依赖规则 ---------------------------------------------------------------


# 功能：Task2 depends Task1，Task1 完成后 Task2 ready，可启动
async def test_dependency_ready_after_dep_completes(tmp_path: Path) -> None:
    mgr = PlanManager(tmp_path)
    await mgr.create_plan(
        [TaskSpec(subject="first"), TaskSpec(subject="second", depends_on=[1])]
    )
    with pytest.raises(ValueError, match="blocked by incomplete dependencies: \\[1\\]"):
        await mgr.update_task(2, status="in_progress")
    await mgr.update_task(1, status="completed")
    task = await mgr.update_task(2, status="in_progress")
    assert task.status == "in_progress"


# 功能：创建计划时检测并拒绝依赖环（1↔2）
async def test_create_plan_rejects_cycle(tmp_path: Path) -> None:
    mgr = PlanManager(tmp_path)
    with pytest.raises(ValueError, match="cycle"):
        await mgr.create_plan(
            [TaskSpec(subject="a", depends_on=[2]), TaskSpec(subject="b", depends_on=[1])]
        )


# 功能：拒绝未知依赖与自依赖
async def test_create_plan_rejects_unknown_and_self_dependency(tmp_path: Path) -> None:
    mgr = PlanManager(tmp_path)
    with pytest.raises(ValueError, match="unknown task id 9"):
        await mgr.create_plan([TaskSpec(subject="a", depends_on=[9])])
    with pytest.raises(ValueError, match="depends on itself"):
        await mgr.create_plan([TaskSpec(subject="a", depends_on=[1])])


# 功能：拒绝空计划与空 subject
async def test_create_plan_rejects_empty(tmp_path: Path) -> None:
    mgr = PlanManager(tmp_path)
    with pytest.raises(ValueError, match="empty plan"):
        await mgr.create_plan([])
    with pytest.raises(ValueError, match="empty subject"):
        await mgr.create_plan([TaskSpec(subject="  ")])


# --- 4. 单 active 与 current_task 追踪 -----------------------------------------


# 功能：同一时刻至多一个 in_progress，第二个启动被拒绝且报错含当前 active id
async def test_only_one_task_in_progress(tmp_path: Path) -> None:
    mgr = PlanManager(tmp_path)
    await mgr.create_plan(_specs("a", "b"))
    await mgr.update_task(1, status="in_progress")
    with pytest.raises(ValueError, match="task 1 is already in_progress"):
        await mgr.update_task(2, status="in_progress")


# 功能：current_task_id 随 in_progress 设置、completed 清空；全部完成时计划收尾
async def test_current_task_lifecycle_and_plan_completion(tmp_path: Path) -> None:
    mgr = PlanManager(tmp_path)
    await mgr.create_plan(_specs("a", "b"))
    await mgr.update_task(1, status="in_progress")
    assert mgr.get_plan().current_task_id == 1
    await mgr.update_task(1, status="completed")
    assert mgr.get_plan().current_task_id is None
    assert mgr.current_task() is None
    assert mgr.get_plan().status == "active"
    await mgr.update_task(2, status="completed")
    assert mgr.get_plan().status == "completed"


# --- 5. 持久化 ----------------------------------------------------------------


# 功能：崩溃恢复——新 PlanManager 从磁盘恢复完整状态
async def test_crash_recovery_reload_from_disk(tmp_path: Path) -> None:
    mgr = PlanManager(tmp_path)
    await mgr.create_plan(_specs("a", "b"))
    await mgr.update_task(1, status="in_progress")
    await mgr.update_task(1, status="completed", result="ok")

    revived = PlanManager(tmp_path)
    plan = revived.get_plan()
    first = plan.get_task(1)
    assert first is not None
    assert first.status == "completed"
    assert first.result == "ok"
    assert plan.version == 1


# 功能：损坏的 plan.json 按"空计划起步"容错，不抛异常
def test_corrupted_plan_json_starts_empty(tmp_path: Path) -> None:
    _write_corrupted(tmp_path)
    mgr = PlanManager(tmp_path)
    assert mgr.get_plan().tasks == []
    assert mgr.render_plan() == ""


# 功能：原子替换——保存后无 .tmp 残留，目标文件始终是合法 JSON
async def test_atomic_replace_leaves_no_tmp(tmp_path: Path) -> None:
    mgr = PlanManager(tmp_path)
    await mgr.create_plan(_specs("a", "b"))
    await mgr.update_task(1, status="in_progress")
    assert not (tmp_path / "plan.json.tmp").exists()
    data: dict[str, Any] = json.loads((tmp_path / "plan.json").read_text(encoding="utf-8"))
    assert data["current_task_id"] == 1
    assert [t["id"] for t in data["tasks"]] == [1, 2]


# --- 6. 计划替换与事件 ----------------------------------------------------------


# 功能：首次创建发 plan.created；全量替换 version 递增并发 plan.updated；旧任务不残留
async def test_replace_plan_bumps_version_and_emits_events(tmp_path: Path) -> None:
    bus = EventBus()
    events = await _collect(bus)
    mgr = PlanManager(tmp_path, bus=bus, run_id="r1")
    await mgr.create_plan(_specs("a", "b"))
    await mgr.create_plan(_specs("c"))

    assert _event_types(events) == ["plan.created", "plan.updated"]
    plan = mgr.get_plan()
    assert plan.version == 2
    assert [t.subject for t in plan.tasks] == ["c"]


# 功能：任务推进按序发布 task.started / task.completed
async def test_task_transitions_emit_events(tmp_path: Path) -> None:
    bus = EventBus()
    events = await _collect(bus)
    mgr = PlanManager(tmp_path, bus=bus, run_id="r1")
    await mgr.create_plan(_specs("a"))
    await mgr.update_task(1, status="in_progress")
    await mgr.update_task(1, status="completed")

    assert _event_types(events) == ["plan.created", "task.started", "task.completed"]
    started = events[1]
    assert started.task_id == 1 and started.subject == "a"  # type: ignore[attr-defined]


# --- 7. 渲染 ------------------------------------------------------------------


# 功能：render_plan 输出 ## Current Plan，completed 只留计数，含 Current 行
async def test_render_plan_compact_format(tmp_path: Path) -> None:
    mgr = PlanManager(tmp_path)
    await mgr.create_plan(
        [
            TaskSpec(subject="inspect code"),
            TaskSpec(subject="fix parser", depends_on=[1], completion_criteria="tests pass"),
        ]
    )
    await mgr.update_task(1, status="in_progress")
    rendered = mgr.render_plan()

    assert rendered.startswith("## Current Plan (v1, 0/2 completed)")
    assert "[>] #1: inspect code" in rendered
    assert "[ ] #2: fix parser" in rendered
    assert "done when: tests pass" in rendered
    assert "(depends: 1)" in rendered
    assert "Current: #1 inspect code" in rendered

    await mgr.update_task(1, status="completed")
    rendered = mgr.render_plan()
    assert "1/2 completed" in rendered
    assert "inspect code" not in rendered  # completed 只留计数


# 功能：无计划时渲染为空，format_list 给出引导
async def test_render_and_list_when_empty(tmp_path: Path) -> None:
    mgr = PlanManager(tmp_path)
    assert mgr.render_plan() == ""
    assert "No plan" in mgr.format_list()


# --- 8. 工具集成 ---------------------------------------------------------------


# 功能：task_plan 工具创建计划并返回带 id 的清单
async def test_task_plan_tool_creates_plan(tmp_path: Path) -> None:
    tool = TaskPlanTool(PlanManager(tmp_path))
    result = await tool.invoke(
        {
            "tasks": [
                {"subject": "inspect code"},
                {"subject": "run tests", "depends_on": [1], "completion_criteria": "pytest passes"},
            ]
        }
    )
    assert result.is_error is False
    assert "#1: inspect code" in result.content
    assert "#2: run tests" in result.content


# 功能：task_plan 工具把环依赖校验失败转为结构化错误
async def test_task_plan_tool_surfaces_validation_errors(tmp_path: Path) -> None:
    tool = TaskPlanTool(PlanManager(tmp_path))
    result = await tool.invoke(
        {
            "tasks": [
                {"subject": "a", "depends_on": [2]},
                {"subject": "b", "depends_on": [1]},
            ]
        }
    )
    assert result.is_error is True
    assert "cycle" in result.content


# 功能：task_update 工具把非法迁移转为结构化错误；task_get/task_list 读同一状态
async def test_update_get_list_tools_roundtrip(tmp_path: Path) -> None:
    mgr = PlanManager(tmp_path)
    await TaskPlanTool(mgr).invoke({"tasks": [{"subject": "a"}]})
    await TaskUpdateTool(mgr).invoke({"task_id": 1, "status": "completed", "result": "done"})

    fetched = await TaskGetTool(mgr).invoke({"task_id": 1})
    assert fetched.is_error is False
    assert json.loads(fetched.content)["status"] == "completed"

    listing = await TaskListTool(mgr).invoke({})
    assert "[x] #1: a" in listing.content

    bad = await TaskUpdateTool(mgr).invoke({"task_id": 1, "status": "pending"})
    assert bad.is_error is True and "terminal" in bad.content

    missing = await TaskGetTool(mgr).invoke({"task_id": 99})
    assert missing.is_error is True


# --- 9. AgentLoop 集成（Gate：system prompt 注入 + 事件存在） --------------------


class _ScriptedProvider:
    """按脚本顺序返回响应，并记录每步收到的 system prompt。"""

    def __init__(self, responses: list[LlmResponse]) -> None:
        self._responses = iter(responses)
        self.system_prompts: list[str | None] = []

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
        self.system_prompts.append(system)
        return next(self._responses)


# 功能：运行 task_plan → task_update → 结束，事件含 plan.created/task.started/task.completed，
#       且后续 LLM 调用的 system prompt 注入 ## Current Plan
async def test_agent_loop_integration(tmp_path: Path) -> None:
    bus = EventBus()
    events = await _collect(bus)
    mgr = PlanManager(tmp_path, bus=bus, run_id="r1")

    registry = ToolRegistry()
    registry.register(TaskPlanTool(mgr))
    registry.register(TaskUpdateTool(mgr))

    def _tc(name: str, inp: dict[str, object], uid: str) -> ToolCallBlock:
        return ToolCallBlock(id=uid, name=name, input=inp)

    provider = _ScriptedProvider(
        [
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    _tc(
                        "task_plan",
                        {
                            "tasks": [
                                {"subject": "inspect code"},
                                {"subject": "run tests", "depends_on": [1]},
                            ]
                        },
                        "t1",
                    )
                ],
            ),
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[_tc("task_update", {"task_id": 1, "status": "in_progress"}, "t2")],
            ),
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[_tc("task_update", {"task_id": 1, "status": "completed"}, "t3")],
            ),
            LlmResponse(stop_reason="end_turn", text="done"),
        ]
    )

    context = ExecutionContext(
        run_id="r1", goal="plan and execute", max_steps=10, plan_renderer=mgr.render_plan
    )
    loop = AgentLoop(provider, registry, bus)  # type: ignore[arg-type]
    await loop.run(context)

    assert context.status == "success"
    types = _event_types(events)
    assert "plan.created" in types
    assert "task.started" in types
    assert "task.completed" in types

    # 第 2 步起 system prompt 已注入计划；第 3 步任务 #1 处于 in_progress
    assert provider.system_prompts[0] is not None
    assert "## Current Plan" not in provider.system_prompts[0]
    assert provider.system_prompts[1] is not None
    assert "## Current Plan" in provider.system_prompts[1]
    assert "[ ] #2: run tests" in provider.system_prompts[1]
    assert provider.system_prompts[2] is not None
    assert "[>] #1: inspect code" in provider.system_prompts[2]

    # 持久化：run 结束后 plan.json 可被新实例恢复
    revived = PlanManager(tmp_path)
    assert revived.get_task(1).status == "completed"  # type: ignore[union-attr]


# 功能： ExecutionContext 的 plan_renderer 返回空串时不注入段落
def test_context_skips_empty_plan_section() -> None:
    context = ExecutionContext(run_id="r1", goal="g", max_steps=5, plan_renderer=lambda: "")
    assert "## Current Plan" not in context.system_prompt()
