"""
计划管理器（PlanManager）。

职责：作为 Agent Runtime 的 Planning State 唯一入口，负责计划的加载、原子持久化、
状态迁移校验、依赖就绪校验、当前任务追踪与计划渲染。
架构位置：位于 Agent 扩展编排层，由 runner 组装并注入工具与 ExecutionContext。
主要流程：task_plan 一次提交完整计划（全量替换，version 递增），task_update 推进单个
任务状态；每次变更经校验后原子写盘（tmp + fsync + os.replace），并旁路发布 plan.*/task.*
事件。

设计边界（LLM 与 Runtime 职责分离）：
- LLM 决定是否规划、如何拆分、何时推进；本模块只维护状态真实性；
- 不调用 LLM，不决定任务顺序，不自动推进 current_task_id；
- 坏 JSON / 缺文件按"空计划起步 + warning"容错，绝不阻塞 run 主流程。
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime
from pathlib import Path

from kama_claude.core.events.bus import EventBus
from kama_claude.core.events.plan import (
    PlanCreatedEvent,
    PlanUpdatedEvent,
    TaskCompletedEvent,
    TaskStartedEvent,
)
from kama_claude.core.task.plan_model import (
    MAX_RENDER_TASKS,
    PlanState,
    Task,
    TaskSpec,
    TaskStatus,
    validate_transition,
)

logger = logging.getLogger(__name__)

LIST_MARKERS = {"pending": "[ ]", "in_progress": "[>]", "completed": "[x]"}


def _now() -> str:
    return datetime.now(UTC).isoformat()


class PlanManager:
    """维护单次 run 的 Planning State：加载、校验、原子落盘、渲染与事件发布。"""

    def __init__(
        self,
        plan_dir: Path,
        *,
        bus: EventBus | None = None,
        run_id: str = "",
    ) -> None:
        self._dir = plan_dir
        self._path = plan_dir / "plan.json"
        self._bus = bus
        self._run_id = run_id
        plan_dir.mkdir(parents=True, exist_ok=True)
        self._plan = self._load()

    # --- 加载与持久化 -------------------------------------------------------

    # 从磁盘加载计划；文件缺失或损坏时按空计划起步并告警，绝不阻塞 run 主流程
    def _load(self) -> PlanState:
        if not self._path.exists():
            return PlanState()
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return PlanState.from_dict(data)
        except (ValueError, OSError) as exc:
            logger.warning(
                "PlanManager: corrupted plan.json at %s (%s); starting with an empty plan",
                self._path,
                exc,
            )
            return PlanState()

    # 原子写盘：先写 .tmp 并 fsync，再 os.replace 覆盖目标文件
    def _save(self, plan: PlanState) -> None:
        plan.updated_at = _now()
        tmp = self._path.with_name("plan.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(plan.to_dict(), indent=2, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self._path)

    # 旁路发布事件；未挂 bus（单测/离线场景）时静默跳过
    async def _publish(self, event: object) -> None:
        if self._bus is not None:
            await self._bus.publish(event)  # type: ignore[arg-type]

    # --- 计划级操作 ---------------------------------------------------------

    # 创建或全量替换计划；依赖合法性、环检测在这里统一把关
    async def create_plan(self, specs: list[TaskSpec]) -> PlanState:
        if not specs:
            raise ValueError("empty plan: provide at least one task")
        for i, spec in enumerate(specs, start=1):
            if not spec.subject.strip():
                raise ValueError(f"task {i} has an empty subject")
        valid_ids = set(range(1, len(specs) + 1))
        for i, spec in enumerate(specs, start=1):
            for dep_id in spec.depends_on:
                if dep_id not in valid_ids:
                    raise ValueError(
                        f"task {i} depends on unknown task id {dep_id}"
                        f" (valid ids: 1..{len(specs)})"
                    )
                if dep_id == i:
                    raise ValueError(f"task {i} depends on itself")

        now = _now()
        tasks = [
            Task(
                id=i,
                subject=spec.subject.strip(),
                description=spec.description,
                depends_on=list(dict.fromkeys(spec.depends_on)),
                completion_criteria=spec.completion_criteria,
                created_at=now,
                updated_at=now,
            )
            for i, spec in enumerate(specs, start=1)
        ]
        is_first = self._plan.version <= 1 and not self._plan.tasks
        plan = PlanState(
            version=self._plan.version + 1 if not is_first else 1,
            status="active",
            current_task_id=None,
            tasks=tasks,
            created_at=now,
            updated_at=now,
        )
        if (cycle := plan.find_cycle()) is not None:
            raise ValueError(f"dependency cycle detected: {' -> '.join(map(str, cycle))}")

        self._plan = plan
        self._save(plan)
        if is_first:
            await self._publish(
                PlanCreatedEvent(
                    run_id=self._run_id, version=plan.version,
                    task_count=len(plan.tasks), ts=_now(),
                )
            )
        else:
            await self._publish(
                PlanUpdatedEvent(
                    run_id=self._run_id, version=plan.version,
                    task_count=len(plan.tasks), ts=_now(),
                )
            )
        return plan

    # --- 任务级操作 ---------------------------------------------------------

    # 推进单个任务状态或补充结果；迁移合法性、单 active、依赖就绪在这里把关
    async def update_task(
        self,
        task_id: int,
        *,
        status: TaskStatus | None = None,
        result: str | None = None,
    ) -> Task:
        plan = self._plan
        task = plan.get_task(task_id)
        if task is None:
            raise ValueError(f"task {task_id} not found")

        if result is not None:
            task.result = result

        if status is not None and status != task.status:
            validate_transition(task.status, status)
            if status == "in_progress":
                self._ensure_single_active(plan, task_id)
                self._ensure_ready(plan, task)
            task.status = status
            if status == "in_progress":
                if not task.started_at:
                    task.started_at = _now()
                plan.current_task_id = task_id
                await self._publish(
                    TaskStartedEvent(
                        run_id=self._run_id, task_id=task.id,
                        subject=task.subject, ts=_now(),
                    )
                )
            elif status == "completed":
                task.completed_at = _now()
                if plan.current_task_id == task_id:
                    plan.current_task_id = None
                await self._publish(
                    TaskCompletedEvent(
                        run_id=self._run_id, task_id=task.id,
                        subject=task.subject, ts=_now(),
                    )
                )
                if plan.all_completed():
                    plan.status = "completed"
        task.updated_at = _now()
        self._save(plan)
        return task

    # 同一时刻至多一个任务处于 in_progress（Codex update_plan 语义）
    def _ensure_single_active(self, plan: PlanState, task_id: int) -> None:
        for t in plan.tasks:
            if t.id != task_id and t.status == "in_progress":
                raise ValueError(
                    f"task {t.id} is already in_progress: "
                    "complete or revert it before starting another"
                )

    # 依赖未全部完成时拒绝启动，并列出未完成依赖
    def _ensure_ready(self, plan: PlanState, task: Task) -> None:
        incomplete = plan.incomplete_deps(task)
        if incomplete:
            raise ValueError(
                f"task {task.id} is blocked by incomplete dependencies: {incomplete}"
            )

    # --- 查询与渲染 ---------------------------------------------------------

    # 返回当前计划（内存态，启动时已从磁盘加载）
    def get_plan(self) -> PlanState:
        return self._plan

    # 按 id 读取任务；不存在抛 ValueError
    def get_task(self, task_id: int) -> Task:
        task = self._plan.get_task(task_id)
        if task is None:
            raise ValueError(f"task {task_id} not found")
        return task

    # 返回当前正在执行的任务；无则 None
    def current_task(self) -> Task | None:
        if self._plan.current_task_id is None:
            return None
        return self._plan.get_task(self._plan.current_task_id)

    # 格式化任务清单（供 task_list 工具返回给 Agent）
    def format_list(self) -> str:
        plan = self._plan
        if not plan.tasks:
            return "No plan. Use task_plan to create one."
        lines = []
        for t in plan.tasks:
            marker = LIST_MARKERS.get(t.status, "[?]")
            deps = f" (depends: {', '.join(map(str, t.depends_on))})" if t.depends_on else ""
            lines.append(f"{marker} #{t.id}: {t.subject}{deps}")
        current = self.current_task()
        if current is not None:
            lines.append(f"Current: #{current.id} {current.subject}")
        return "\n".join(lines)

    # 渲染进 system prompt 的 "## Current Plan" 段落；无计划返回空串
    # 只展开未完成任务（completed 仅保留计数），控制每步注入的 token 成本
    def render_plan(self) -> str:
        plan = self._plan
        if not plan.tasks:
            return ""
        done = sum(1 for t in plan.tasks if t.status == "completed")
        header = f"## Current Plan (v{plan.version}, {done}/{len(plan.tasks)} completed)"
        lines = [header]
        active = [t for t in plan.tasks if t.status != "completed"]
        current = self.current_task()
        for t in active[:MAX_RENDER_TASKS]:
            marker = LIST_MARKERS.get(t.status, "[?]")
            parts = [f"{marker} #{t.id}: {t.subject}"]
            criteria = f" — done when: {t.completion_criteria}" if t.completion_criteria else ""
            deps = f" (depends: {', '.join(map(str, t.depends_on))})" if t.depends_on else ""
            lines.append("".join(parts) + criteria + deps)
        if len(active) > MAX_RENDER_TASKS:
            lines.append(f"... {len(active) - MAX_RENDER_TASKS} more tasks omitted")
        if current is not None:
            lines.append(f"Current: #{current.id} {current.subject}")
        return "\n".join(lines)
