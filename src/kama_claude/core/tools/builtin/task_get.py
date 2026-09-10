"""
单任务查询工具。

职责：允许 Agent 读取某个任务的完整内容、状态与依赖关系。
架构位置：位于 Agent 扩展编排层，为主执行循环提供角色、计划、委派或提示词能力。
主要流程：校验 task_id，经 TaskManager 加载对应 JSON 并以序列化文本返回。
"""

from __future__ import annotations

import json

from pydantic import BaseModel, ConfigDict

from kama_claude.core.task.manager import TaskManager
from kama_claude.core.tools.base import BaseTool, ToolResult


class TaskGetParams(BaseModel):
    """校验单任务查询工具的任务 ID 参数。"""

    model_config = ConfigDict(extra="ignore")
    task_id: int


class TaskGetTool(BaseTool):
    """按 id 读取单个任务的完整信息。"""

    params_model = TaskGetParams
    name = "task_get"
    description = "Fetch one task by id, including its full description and dependencies."
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "task_id": {"type": "integer", "description": "Id of the task to fetch."},
        },
        "required": ["task_id"],
    }

    # 绑定本次 run 的任务清单管理器
    def __init__(self, task_manager: TaskManager) -> None:
        self._tasks = task_manager

    # 读取任务；不存在时返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = TaskGetParams.model_validate(params)
        try:
            task = self._tasks.get(p.task_id)
        except ValueError as exc:
            return ToolResult(content=str(exc), is_error=True, error_type="runtime_error")
        return ToolResult(content=json.dumps(task.to_dict(), ensure_ascii=False))
