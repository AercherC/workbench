"""自然语言仓库任务入口。模型选择何时调用，Host 冻结权限并独立验收。"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from filelock import Timeout

from nanobot.agent.tools.base import Tool, ToolResult, tool_parameters
from nanobot.agent.tools.context import RequestContext, current_request_context
from nanobot.agent.tools.schema import StringSchema, tool_parameters_schema
from nanobot.bus.events import INBOUND_META_REPOSITORY_TASK
from nanobot.runtime_context import RuntimeContextBlock, wrap_runtime_context_lines
from nanobot.session.recovery import RECOVERY_INBOUND_METADATA_KEY

if TYPE_CHECKING:
    from nanobot.runtime_context import RuntimeContextProvider


@dataclass(frozen=True)
class _Admission:
    """仅从可信的当前请求读取项目、所属会话和幂等身份。"""

    project: Path
    owner: str
    request_id: str


def _admission(request: RequestContext | None) -> _Admission | None:
    """仅接受 Gateway 标记的当前持久用户请求，内部恢复不创建任务。"""
    if (
        request is None or request.channel != "websocket"
        or request.metadata.get(INBOUND_META_REPOSITORY_TASK) is not True
        or not request.persist_session or not request.original_user_text
        or request.original_user_text.lstrip().startswith(("/", "!"))
        or not request.session_key or not request.session_generation or not request.turn_id
        or request.workspace_scope is None
        or RECOVERY_INBOUND_METADATA_KEY in request.metadata
    ):
        return None
    return _Admission(
        request.workspace_scope.project_path, request.session_key,
        f"{request.session_generation}:{request.turn_id}",
    )


@tool_parameters(tool_parameters_schema(
    registered_goal=StringSchema("The exact registered goal shown in this turn's runtime context."),
    required=["registered_goal"],
))
class RunRepositoryTaskTool(Tool):
    """执行当前项目预注册的修复目标，参数只用于核对已展示的目标。"""

    @property
    def name(self) -> str:
        return "run_repository_task"

    @property
    def description(self) -> str:
        return (
            "Run the current project's registered repair through automatic independent verification. "
            "Use only when the latest user explicitly asks you to execute a repair matching the "
            "registered goal shown in runtime context. Let the Host handle all edits and tests for "
            "that repair. Skip for questions, reviews, status checks, unrelated requests, and "
            "when no registered goal is shown. Report the Host result and stop reason. "
            "This tool delivers a candidate in a task workspace."
        )

    @property
    def exclusive(self) -> bool:
        """受控修复独占工具批次中的执行时段。"""
        return True

    def runtime_context_provider(self) -> RuntimeContextProvider:
        """在当前已注册项目的会话中提示实际可执行的目标。"""
        return self._context

    async def _context(self, request: RequestContext) -> RuntimeContextBlock | None:
        from nanobot.tasks.host import TaskError, TaskHost, home

        admission = _admission(request)
        if admission is None:
            return None
        try:
            registered_goal = TaskHost.registered_goal(home(), admission.project)
        except (TaskError, sqlite3.Error):
            return None
        if registered_goal is None:
            return None
        goal = json.dumps(registered_goal, ensure_ascii=False).replace("[", "\\u005b").replace("]", "\\u005d")
        return RuntimeContextBlock(source=self.name, content=wrap_runtime_context_lines([
            "Registered repository task goal (JSON): " + goal,
            "If the user's request matches this goal and asks for execution, use run_repository_task.",
        ]))

    async def execute(self, registered_goal: str, **kwargs: object) -> ToolResult:
        """从 Gateway 绑定的会话获得授权，并返回 Host 的真实验收结果。"""
        from nanobot.tasks.host import TaskError, TaskHost, home, task_runtime_factory

        request = current_request_context()
        admission = _admission(request)
        if request is None or admission is None or request.runtime is None or kwargs or not registered_goal:
            return self.error("Repository tasks require an authorized persistent WebUI project request.")
        root = home()
        if not (root / "host.sqlite3").is_file():
            return self.error("The selected project has no registered repair task.")
        try:
            host = TaskHost(root)
            factory = task_runtime_factory(request.runtime)
            result = await host.run_autonomously(
                project=admission.project, owner=admission.owner, request_id=admission.request_id,
                expected_goal=registered_goal, runtime_factory=factory,
            )
        except TaskError as error:
            return self.error(str(error))
        except Timeout:
            return self.error("Another repository task is active. Report this status to the user.")
        except (ValueError, sqlite3.Error):
            return self.error("Repository task configuration is unavailable.")
        return ToolResult(json.dumps({
            "task_id": result["task_id"], "goal": result["goal"], "status": result["status"],
            "delivery_id": result["delivery_id"],
            "verification": result["result"].get("verification"),
            "autonomous": result["result"].get("autonomous"),
        }, ensure_ascii=False))
