"""
任务列表工具。

职责：允许 Agent 一次性查看当前 run 的全部任务与依赖状态。
架构位置：位于 Agent 扩展编排层，为主执行循环提供角色、计划、委派或提示词能力。
主要流程：调用 TaskManager 汇总任务并按状态标记格式化为文本清单返回。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from kama_claude.core.task.manager import TaskManager
from kama_claude.core.tools.base import BaseTool, ToolResult


class TaskListParams(BaseModel):
    """任务列表工具不接收参数，仅用于拒绝多余字段。"""

    model_config = ConfigDict(extra="ignore")


class TaskListTool(BaseTool):
    """列出当前 run 的全部任务。"""

    params_model = TaskListParams
    name = "task_list"
    description = (
        "List all tasks in this run with their status markers and blocking dependencies."
    )
    input_schema: dict[str, object] = {"type": "object", "properties": {}, "required": []}

    # 绑定本次 run 的任务清单管理器
    def __init__(self, task_manager: TaskManager) -> None:
        self._tasks = task_manager

    # 返回格式化后的任务清单文本
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        TaskListParams.model_validate(params)
        return ToolResult(content=self._tasks.format_list())
