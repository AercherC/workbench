"""
任务列表工具。

职责：允许 Agent 一次性查看当前 run 的完整计划、依赖状态与当前任务。
架构位置：位于 Agent 扩展编排层，为 Agent 自主规划提供可信状态查询。
主要流程：调用 PlanManager 按状态标记格式化计划清单（含 Current 行）并返回。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from kama_claude.core.task.plan_manager import PlanManager
from kama_claude.core.tools.base import BaseTool, ToolResult


class TaskListParams(BaseModel):
    """任务列表工具不接收参数，仅用于拒绝多余字段。"""

    model_config = ConfigDict(extra="ignore")


class TaskListTool(BaseTool):
    """列出当前 run 的完整任务计划。"""

    params_model = TaskListParams
    name = "task_list"
    description = (
        "List the full task plan with status markers ([x] done, [>] in progress, [ ] pending), "
        "dependency info, and the currently active task."
    )
    input_schema: dict[str, object] = {"type": "object", "properties": {}, "required": []}

    # 绑定本次 run 的计划管理器
    def __init__(self, plan_manager: PlanManager) -> None:
        self._plans = plan_manager

    # 返回格式化后的计划清单文本
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        TaskListParams.model_validate(params)
        return ToolResult(content=self._plans.format_list())
