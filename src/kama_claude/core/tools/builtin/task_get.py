"""
单任务查询工具。

职责：允许 Agent 读取某个任务的完整内容、状态、依赖与执行结果。
架构位置：位于 Agent 扩展编排层，为 Agent 自主规划提供可信状态查询。
主要流程：校验 task_id，经 PlanManager 从计划状态读取并以序列化文本返回。
"""

from __future__ import annotations

import json

from pydantic import BaseModel, ConfigDict

from kama_claude.core.task.plan_manager import PlanManager
from kama_claude.core.tools.base import BaseTool, ToolResult


class TaskGetParams(BaseModel):
    """校验单任务查询工具的任务 ID 参数。"""

    model_config = ConfigDict(extra="ignore")
    task_id: int


class TaskGetTool(BaseTool):
    """按 id 读取单个任务的完整信息。"""

    params_model = TaskGetParams
    name = "task_get"
    description = "Fetch one task by id, including its description, dependencies and result."
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "task_id": {"type": "integer", "description": "Id of the task to fetch."},
        },
        "required": ["task_id"],
    }

    # 绑定本次 run 的计划管理器
    def __init__(self, plan_manager: PlanManager) -> None:
        self._plans = plan_manager

    # 读取任务；不存在时返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = TaskGetParams.model_validate(params)
        try:
            task = self._plans.get_task(p.task_id)
        except ValueError as exc:
            return ToolResult(content=str(exc), is_error=True, error_type="runtime_error")
        return ToolResult(content=json.dumps(task.to_dict(), ensure_ascii=False))
