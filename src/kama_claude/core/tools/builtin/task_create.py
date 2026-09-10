"""
任务创建工具。

职责：允许 Agent 为当前 run 建立结构化任务项，作为自主规划的落点。
架构位置：位于 Agent 扩展编排层，为主执行循环提供角色、计划、委派或提示词能力。
主要流程：校验 subject、description 与依赖列表，经 TaskManager 写盘后回传任务 JSON。
"""

from __future__ import annotations

import json

from pydantic import BaseModel, ConfigDict

from kama_claude.core.task.manager import TaskManager
from kama_claude.core.tools.base import BaseTool, ToolResult


class TaskCreateParams(BaseModel):
    """校验任务创建工具的主题、描述与依赖参数。"""

    model_config = ConfigDict(extra="ignore")
    subject: str
    description: str = ""
    blocked_by: list[int] = []


class TaskCreateTool(BaseTool):
    """创建一个新的计划任务。"""

    params_model = TaskCreateParams
    name = "task_create"
    description = (
        "Create a task in this run's task list and return it with its assigned id. "
        "Use blocked_by to declare ids that must complete first."
    )
    input_schema: dict[str, object] = {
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
            "blocked_by": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Ids of tasks that must complete before this one starts.",
            },
        },
        "required": ["subject"],
    }

    # 绑定本次 run 的任务清单管理器
    def __init__(self, task_manager: TaskManager) -> None:
        self._tasks = task_manager

    # 创建任务；依赖不存在或参数非法时返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = TaskCreateParams.model_validate(params)
        subject = p.subject.strip()
        if not subject:
            return ToolResult(content="empty subject", is_error=True, error_type="schema_error")
        try:
            task = self._tasks.create(subject, p.description, p.blocked_by)
        except ValueError as exc:
            return ToolResult(content=str(exc), is_error=True, error_type="runtime_error")
        return ToolResult(content=json.dumps(task.to_dict(), ensure_ascii=False))
