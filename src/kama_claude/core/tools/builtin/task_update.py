"""
任务推进工具。

职责：允许 Agent 推进单个任务的状态迁移或补充执行结果。
架构位置：位于 Agent 扩展编排层，是 Planning State 的运行时推进入口。
主要流程：校验 task_id 与状态，经 PlanManager 校验迁移合法性（completed 为终态）、
单 active 约束与依赖就绪后原子写盘，回传更新后的任务 JSON。
"""

from __future__ import annotations

import json

from pydantic import BaseModel, ConfigDict

from kama_claude.core.task.plan_manager import PlanManager
from kama_claude.core.task.plan_model import TaskStatus
from kama_claude.core.tools.base import BaseTool, ToolResult


class TaskUpdateParams(BaseModel):
    """校验任务推进工具的目标 ID、新状态与结果参数。"""

    model_config = ConfigDict(extra="ignore")
    task_id: int
    status: TaskStatus | None = None
    result: str | None = None


class TaskUpdateTool(BaseTool):
    """更新任务状态或补充执行结果。"""

    params_model = TaskUpdateParams
    name = "task_update"
    description = (
        "Advance one task's status (pending -> in_progress -> completed) or attach a result. "
        "completed is terminal: a wrong completed task is fixed by re-planning via task_plan. "
        "Only one task may be in_progress at a time, and a task cannot start while its "
        "depends_on tasks are incomplete."
    )
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "task_id": {"type": "integer", "description": "Id of the task to update."},
            "status": {
                "type": "string",
                "enum": ["pending", "in_progress", "completed"],
                "description": "New status for the task.",
            },
            "result": {
                "type": "string",
                "description": "Optional outcome summary, e.g. the verifying command output.",
            },
        },
        "required": ["task_id"],
    }

    # 绑定本次 run 的计划管理器
    def __init__(self, plan_manager: PlanManager) -> None:
        self._plans = plan_manager

    # 推进任务；任务不存在、迁移非法、依赖未就绪等返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = TaskUpdateParams.model_validate(params)
        try:
            task = await self._plans.update_task(
                p.task_id, status=p.status, result=p.result
            )
        except ValueError as exc:
            return ToolResult(content=str(exc), is_error=True, error_type="runtime_error")
        return ToolResult(content=json.dumps(task.to_dict(), ensure_ascii=False))
