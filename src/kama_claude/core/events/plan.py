"""
计划事件层（Planning Events）。

职责：把 PlanState 的创建、替换与任务状态推进发布为结构化事件，
由 EventWriter 落盘、供离线评测（trace_analyzer）消费；TUI 未接入。
架构位置：位于可观测性基础设施层，作为 EventBus 的生产者旁路发布，不参与 Agent 执行决策。
主要流程：PlanManager 在计划变更时构造事件并发布到 EventBus，由 EventWriter 持久化。

设计边界（沿用 activity/observer 层先例）：
- 事件定义在 core/events/ 下，不进 bus/events.py 的 Event 联合（envelope 为 dict 泛型）；
- WIRE_PROTOCOL.md 不含本组事件（与 agent.activity / agent.observer 同策略）；
- 只记录运行事实，不做任何决策。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class PlanCreatedEvent(BaseModel):
    """plan.created：本 run 首次创建计划。"""

    type: Literal["plan.created"] = "plan.created"
    run_id: str
    version: int
    task_count: int
    ts: str


class PlanUpdatedEvent(BaseModel):
    """plan.updated：计划被 task_plan 全量替换（version 递增）。"""

    type: Literal["plan.updated"] = "plan.updated"
    run_id: str
    version: int
    task_count: int
    ts: str


class TaskStartedEvent(BaseModel):
    """task.started：任务从 pending 迁移到 in_progress。"""

    type: Literal["task.started"] = "task.started"
    run_id: str
    task_id: int
    subject: str
    ts: str


class TaskCompletedEvent(BaseModel):
    """task.completed：任务迁移到 completed。"""

    type: Literal["task.completed"] = "task.completed"
    run_id: str
    task_id: int
    subject: str
    ts: str


__all__ = [
    "PlanCreatedEvent",
    "PlanUpdatedEvent",
    "TaskCompletedEvent",
    "TaskStartedEvent",
]
