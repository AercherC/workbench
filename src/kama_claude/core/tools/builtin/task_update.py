"""
任务更新工具。

职责：允许 Agent 推进任务状态、补充或解除任务之间的依赖关系。
架构位置：位于 Agent 扩展编排层，为主执行循环提供角色、计划、委派或提示词能力。
主要流程：校验 task_id 与状态，经 TaskManager 校验状态迁移并写盘，回传更新后的任务 JSON。
"""

from __future__ import annotations

import json

from pydantic import BaseModel, ConfigDict

from kama_claude.core.task.manager import TaskManager
from kama_claude.core.task.model import TaskStatus
from kama_claude.core.tools.base import BaseTool, ToolResult


class TaskUpdateParams(BaseModel):
    """校验任务更新工具的目标 ID、新状态与依赖增删参数。"""

    model_config = ConfigDict(extra="ignore")
    task_id: int
    status: TaskStatus | None = None
    add_blocked_by: list[int] = []
    remove_blocked_by: list[int] = []


class TaskUpdateTool(BaseTool):
    """更新任务的状态或依赖关系。"""

    params_model = TaskUpdateParams
    name = "task_update"
    description = (
        "Update a task's status or its dependency list. "
        "Marking a task completed automatically removes it from other tasks' blocked_by. "
        "Status must be one of: pending, in_progress, completed."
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
            "add_blocked_by": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Task ids to add as blockers.",
            },
            "remove_blocked_by": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Task ids to remove from the blockers list.",
            },
        },
        "required": ["task_id"],
    }

    # 绑定本次 run 的任务清单管理器
    def __init__(self, task_manager: TaskManager) -> None:
        self._tasks = task_manager

    # 更新任务；任务不存在或状态非法时返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = TaskUpdateParams.model_validate(params)
        try:
            task = self._tasks.update(
                p.task_id,
                status=p.status,
                add_blocked_by=p.add_blocked_by or None,
                remove_blocked_by=p.remove_blocked_by or None,
            )
        except ValueError as exc:
            return ToolResult(content=str(exc), is_error=True, error_type="runtime_error")
        return ToolResult(content=json.dumps(task.to_dict(), ensure_ascii=False))
