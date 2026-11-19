"""单用户可信本地执行：复用原生文件工具和命令会话，不提供进程隔离。"""
from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from nanobot.agent.context import ContextBuilder
from nanobot.agent.loop import AgentLoop
from nanobot.agent.model_runtime import ModelRuntimeResolver
from nanobot.agent.tools.base import Tool, ToolResult
from nanobot.agent.tools.exec_session import ExecSessionManager
from nanobot.agent.tools.filesystem import EditFileTool, ListDirTool, ReadFileTool, WriteFileTool
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.bus import MessageBus
from nanobot.tasks.results import TaskToolResult

if TYPE_CHECKING:
    from nanobot.providers.base import LLMProvider
    from nanobot.session.manager import SessionManager
    from nanobot.utils.llm_runtime import LLMRuntime


def materials_match(root: Path, expected: dict[Path, bytes]) -> bool:
    """验证程序产生的缓存不参与检查；每个受保护输入必须仍是原字节。"""
    for relative, content in expected.items():
        path = root / relative
        if (path.is_symlink() or not path.is_file() or path.resolve() != path
                or path.read_bytes() != content):
            return False
    return True


class LocalTaskContext(ContextBuilder):
    """任务不继承聊天工具或宿主路径提示。"""

    def __init__(self, workspace: Path, *, submission: bool = False):
        super().__init__(workspace)
        self.submission = submission

    def build_system_prompt(self, **_kwargs: object) -> str:
        verification = (
            "Submit the candidate with submit_candidate for independent Host verification. "
            if self.submission else "The verify tool runs the fixed Host verification command. "
        )
        return ("Repair the supplied trusted local project. Use relative paths. Read before editing. "
                "Only the specified implementation file is writable. "
                + verification + "No shell or background tools are available. "
                "Continue from persisted results without repeating edits. Report failures accurately.")


# 只覆盖与通用工作台不同的说明；Host 的两个无参数动作共用任务生命周期。
_TASK_DESCRIPTIONS = {
    "write_file": "Write the entire allowed file. Use edit_file for a partial change.",
    "edit_file": "Replace matching text in the allowed file. occurrence, line_hint and replace_all are mutually exclusive.",
    "verify": "Run the fixed Host verification command. No arguments.",
    "submit_candidate": (
        "Submit the current candidate for independent Host verification. "
        "If checks fail, use the diagnostic evidence to repair and submit again. "
        "After acceptance, report the result. If you cannot finish, explain what remains."
    ),
}


class LocalTaskTool(Tool):
    """所有模型可见的任务动作在同一入口检查运行状态，含提交与固定验证。"""
    _plugin_discoverable = False

    def __init__(
        self, environment: LocalTaskEnvironment, name: str,
        *, submit: Callable[[], Awaitable[TaskToolResult]] | None = None,
    ):
        self.environment = environment
        self._name = name
        self.native = environment.tools.get(name)
        self._submit = submit

    @property
    def name(self) -> str:
        return self._name

    @property
    def description(self) -> str:
        if self.native is None:
            return _TASK_DESCRIPTIONS[self.name]
        return _TASK_DESCRIPTIONS.get(self.name, self.native.description)

    @property
    def parameters(self) -> dict[str, Any]:
        return self.native.parameters if self.native else {"type": "object", "properties": {}, "additionalProperties": False}

    async def execute(self, **kwargs: Any) -> ToolResult:
        env = self.environment
        if env.interruption_reason or not env.active:
            return TaskToolResult("Task execution unavailable; inspect before continuing.", status="denied", reason="backend_error")
        try:
            if self._submit is not None:
                return await self._submit()
            return await env.call(self.name, kwargs)
        except BaseException as error:
            env.interruption_reason = "cancelled" if isinstance(error, asyncio.CancelledError) else "backend_error"
            env.active = False
            raise


class LocalTaskEnvironment:
    """每次任务拥有独立会话管理器；取消不会关闭其他聊天的进程。"""

    def __init__(self, workspace: Path, writable_paths: tuple[str, ...], verify: tuple[str, ...], *, timeout: int = 60):
        self.workspace = workspace.resolve()
        self.writable_paths, self.verify, self.timeout = writable_paths, verify, timeout
        self.sessions = ExecSessionManager()
        self.active = False
        self.interruption_reason: str | None = None
        # 原生工具的参数 schema 由装饰器在运行时生成。
        self.tools: dict[str, Tool] = {tool.name: tool for tool in (
            ReadFileTool(workspace=self.workspace, allowed_dir=self.workspace),  # pyright: ignore[reportAbstractUsage]
            WriteFileTool(workspace=self.workspace, allowed_dir=self.workspace),  # pyright: ignore[reportAbstractUsage]
            EditFileTool(workspace=self.workspace, allowed_dir=self.workspace),  # pyright: ignore[reportAbstractUsage]
            ListDirTool(workspace=self.workspace, allowed_dir=self.workspace),  # pyright: ignore[reportAbstractUsage]
        )}

    async def start(self) -> None:
        """显式本地模式，不探测容器，也没有失败回退。"""
        self.active = True

    def create_loop(
        self, provider: LLMProvider, *, runtime: LLMRuntime | None = None,
        sessions: SessionManager | None = None, submit: Callable[[], Awaitable[TaskToolResult]] | None = None,
    ) -> AgentLoop:
        """按任务装配上下文和工具。手动片段开放固定验证，自主修复交由 Host 验收。"""
        registry = ToolRegistry()
        for name in self.tools:
            registry.register(LocalTaskTool(self, name))
        control = "verify" if submit is None else "submit_candidate"
        registry.register(LocalTaskTool(self, control, submit=submit))
        loop = AgentLoop(
            bus=MessageBus(), provider=provider, workspace=self.workspace,
            model=runtime.model if runtime else provider.get_default_model(), max_iterations=12,
            context_window_tokens=runtime.context_window_tokens if runtime else None,
            restrict_to_workspace=True, session_manager=sessions, tool_registry=registry,
            context_builder=LocalTaskContext(self.workspace, submission=submit is not None),
            load_default_tools=False,
        )
        if runtime is not None:
            loop.runtime_resolver = ModelRuntimeResolver(runtime)
        return loop

    async def verify_once(self) -> TaskToolResult:
        """在独立副本执行固定命令，进程和资源回收完成后才将结果交给 Host。"""
        try:
            await self.start()
            return await self.call("verify", {})
        finally:
            await self.aclose()

    async def call(self, name: str, arguments: dict[str, Any]) -> TaskToolResult:
        """按任务授权分派文件操作或固定验证，返回供 Host 和指标共用的结构化结果。"""
        if not self.active or self.interruption_reason:
            return TaskToolResult("Task execution unavailable", status="denied", reason="backend_error")
        if name == "verify":
            if arguments:
                return TaskToolResult("Verification accepts no arguments", status="denied", reason="policy_or_arguments")
            _, poll = await self.sessions.start(
                command=list(self.verify), cwd=str(self.workspace),
                env={**{key: value for key, value in os.environ.items()
                       if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "TMP", "TEMP", "LANG", "LC_ALL"}},
                     "PYTHONDONTWRITEBYTECODE": "1"}, timeout=self.timeout,
                shell_program=None, login=False, yield_time_ms=0, max_output_chars=10000,
                owner_session_key="task", until_exit=True, stdin=asyncio.subprocess.DEVNULL,
            )
            if poll.terminated or poll.failed or poll.exit_code is None:
                self.interruption_reason = "timeout" if poll.timed_out else "backend_error"
                self.active = False
            return TaskToolResult(f"exit_code={poll.exit_code}\n{poll.output}",
                                  status="success" if poll.exit_code == 0 and not self.interruption_reason else "failure",
                                  reason=self.interruption_reason or ("nonzero_exit" if poll.exit_code else ""),
                                  exit_code=poll.exit_code)
        # 额外读根、媒体目录和请求工作区不能扩大任务的权限范围。
        path = Path(arguments.get("path", "."))
        resolved = (self.workspace / path).resolve()
        if not resolved.is_relative_to(self.workspace) or (
            name in {"write_file", "edit_file"} and
            resolved not in {self.workspace / item for item in self.writable_paths}
        ):
            return TaskToolResult("Path is outside task file scope", status="denied", reason="policy_or_arguments")
        native = self.tools.get(name)
        if native is None:
            return TaskToolResult("Unsupported task tool", status="denied", reason="policy_or_arguments")
        result = await native.execute(**{**arguments, "path": str(resolved)})
        return TaskToolResult(str(result), status="failure" if getattr(result, "is_error", False) else "success")

    async def aclose(self) -> None:
        """只回收本次环境创建的命令与启动预约。"""
        self.active = False
        await self.sessions.close_all()
