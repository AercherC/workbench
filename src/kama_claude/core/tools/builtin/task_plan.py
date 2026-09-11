"""
计划创建/替换工具。

职责：允许 Agent 一次性提交完整计划，或在执行中全量替换现有计划（重规划）。
架构位置：位于 Agent 扩展编排层，为 Agent 自主规划提供唯一落点。
主要流程：校验任务列表，经 PlanManager 分配 id、校验依赖与环后原子落盘，
返回渲染后的计划文本（含任务 id，供后续 task_update 引用）。

语义（对齐 Codex update_plan / LangChain write_todos 的全量替换）：
- 首次调用创建计划并发 plan.created 事件；
- 再次调用为全量替换，version 递增并发 plan.updated 事件；
- 已完成任务发现做错时，重规划（重新调用本工具）是唯一的返工通道。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from kama_claude.core.task.plan_manager import PlanManager
from kama_claude.core.task.plan_model import TaskSpec
from kama_claude.core.tools.base import BaseTool, ToolResult


class TaskPlanItem(BaseModel):
    """校验计划中单个任务的描述字段。"""

    model_config = ConfigDict(extra="ignore")
    subject: str
    description: str = ""
    depends_on: list[int] = []
    completion_criteria: str = ""


class TaskPlanParams(BaseModel):
    """校验计划工具的任务列表参数。"""

    model_config = ConfigDict(extra="ignore")
    tasks: list[TaskPlanItem]


class TaskPlanTool(BaseTool):
    """创建或全量替换本次 run 的任务计划。"""

    params_model = TaskPlanParams
    name = "task_plan"
    description = (
        "Create or replace the full task plan for this run. Provide the complete list of "
        "tasks with dependencies (depends_on refers to 1-based positions in this list) and "
        "verifiable completion_criteria. Calling it again replaces the whole plan and bumps "
        "the version — use this to re-plan when a completed task turns out wrong. "
        "At most one task can be in_progress at a time; advance tasks with task_update."
    )
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "tasks": {
                "type": "array",
                "description": "The full ordered task list. Ids follow list position (1-based).",
                "items": {
                    "type": "object",
                    "properties": {
                        "subject": {
                            "type": "string",
                            "description": "Short imperative title, e.g. 'Fix authentication bug'.",
                        },
                        "description": {
                            "type": "string",
                            "description": "Optional detail about what the task involves.",
                        },
                        "depends_on": {
                            "type": "array",
                            "items": {"type": "integer"},
                            "description": "Ids (1-based) of tasks that must complete first.",
                        },
                        "completion_criteria": {
                            "type": "string",
                            "description": "How completion will be verified, e.g. 'pytest passes'.",
                        },
                    },
                    "required": ["subject"],
                },
            },
        },
        "required": ["tasks"],
    }

    # 绑定本次 run 的计划管理器
    def __init__(self, plan_manager: PlanManager) -> None:
        self._plans = plan_manager

    # 创建/替换计划；空列表、未知依赖、环等校验失败时返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = TaskPlanParams.model_validate(params)
        specs = [
            TaskSpec(
                subject=item.subject,
                description=item.description,
                depends_on=item.depends_on,
                completion_criteria=item.completion_criteria,
            )
            for item in p.tasks
        ]
        try:
            plan = await self._plans.create_plan(specs)
        except ValueError as exc:
            return ToolResult(content=str(exc), is_error=True, error_type="runtime_error")
        header = f"Plan v{plan.version} created with {len(plan.tasks)} tasks."
        return ToolResult(content=header + "\n" + self._plans.format_list())
