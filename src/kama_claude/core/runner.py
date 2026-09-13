"""
Agent 单次运行编排器。

职责：组装上下文、模型、工具、权限、事件、MCP 和子 Agent，执行一次完整 run。
架构位置：位于 Core 核心运行层，连接 IPC 服务、Agent 执行循环及各领域组件。
主要流程：准备历史与目录，注册能力，创建 AgentLoop，保存新增消息并返回最终状态。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from kama_claude.core.actions.snapshot import SemanticsSnapshotEvent
from kama_claude.core.actions.tracker import ActionSemanticsTracker
from kama_claude.core.bus.events import (
    LlmUsageEvent,
    RunFinishedEvent,
    RunStartedEvent,
)
from kama_claude.core.checkpoints import CheckpointCommitter
from kama_claude.core.compact.compactor import Compactor
from kama_claude.core.config import KamaConfig
from kama_claude.core.context import ExecutionContext, build_environment_context
from kama_claude.core.events.bus import EventBus, EventHandler
from kama_claude.core.events.writer import EventWriter
from kama_claude.core.llm import make_provider
from kama_claude.core.llm.base import LLMProvider
from kama_claude.core.loop import AgentLoop
from kama_claude.core.loop_guard import RepetitionGuard
from kama_claude.core.mcp.server import McpServerManager
from kama_claude.core.memory.loader import load_context_file
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.runs import RUNS_DIR, new_run_id
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore
from kama_claude.core.subagent.registry import BackgroundTaskRegistry
from kama_claude.core.subagent.tool import AgentResultTool, SpawnAgentTool
from kama_claude.core.task.plan_manager import PlanManager
from kama_claude.core.tools.builtin import (
    BashTool,
    EditTool,
    GlobTool,
    GrepTool,
    ListDirTool,
    NoteSaveTool,
    ReadFileTool,
    TaskGetTool,
    TaskListTool,
    TaskPlanTool,
    TaskUpdateTool,
    WriteFileTool,
)
from kama_claude.core.tools.file_state import FileStateRegistry
from kama_claude.core.tools.registry import ToolRegistry
from kama_claude.core.tools.sandbox import SandboxSpec
from kama_claude.core.tools.workspace import resolve_workspace


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class RunOutcome:
    """封装一次 Agent run 的最终状态、文本结果和结束原因。"""

    status: str
    result: str
    reason: str | None


class AgentRunner:
    # 组装所有运行时依赖，准备执行一次完整的 agent run
    """装配一次 Agent run 所需依赖并协调其完整生命周期。"""

    def __init__(
        self,
        config: KamaConfig,
        *,
        bus: EventBus | None = None,
        provider: LLMProvider | None = None,
        extra_handlers: list[EventHandler] | None = None,
        runs_dir: Path | None = None,
        permission_manager: PermissionManager | None = None,
        mcp_manager: McpServerManager | None = None,
    ) -> None:
        self._config = config
        self._bus = bus
        self._provider = provider
        self._extra_handlers: list[EventHandler] = extra_handlers or []
        self._runs_dir = runs_dir or RUNS_DIR
        self._permission_manager = permission_manager
        self._mcp_manager = mcp_manager
        # 跨 run 共享的后台 subagent 任务注册表
        self._task_registry = BackgroundTaskRegistry()

    # 构建工具注册表，注入 PlanManager（任务工具共享同一实例）；可选注入 SpawnAgentTool
    def _build_registry(
        self,
        plan_manager: PlanManager,
        *,
        session: Session | None = None,
        store: SessionStore | None = None,
        run_id: str | None = None,
        provider: LLMProvider | None = None,
        bus: EventBus | None = None,
        child_runs_dir: Path | None = None,
        session_id: str = "",
        tool_whitelist: list[str] | None = None,
        workspace: Path | None = None,
        sandbox_spec: SandboxSpec | None = None,
    ) -> ToolRegistry:
        allowed: set[str] | None = set(tool_whitelist) if tool_whitelist else None

        def _ok(name: str) -> bool:
            return allowed is None or name in allowed

        registry = ToolRegistry()
        # 读状态注册表：read/write/edit 三个工具共享一份 run 级指纹，支撑乐观并发校验
        file_state = FileStateRegistry()
        # 文件系统工具统一以会话 workspace 为相对路径根；None 时维持 daemon cwd 语义
        for t in [
            ReadFileTool(workspace, file_state),
            BashTool(workspace, sandbox_spec=sandbox_spec),
            WriteFileTool(workspace, file_state),
            EditTool(workspace, file_state),
            ListDirTool(workspace),
            GlobTool(workspace),
            GrepTool(workspace),
        ]:
            if _ok(t.name):
                registry.register(t)
        for t in [
            TaskPlanTool(plan_manager),
            TaskUpdateTool(plan_manager),
            TaskListTool(plan_manager),
            TaskGetTool(plan_manager),
        ]:
            if _ok(t.name):
                registry.register(t)
        if session is not None and store is not None and run_id is not None:
            note_tool = NoteSaveTool(store, session.id, run_id)
            if _ok(note_tool.name):
                registry.register(note_tool)
        if provider is not None and bus is not None and run_id is not None:
            runs_dir = child_runs_dir or self._runs_dir
            if _ok("spawn_agent"):
                registry.register(
                    SpawnAgentTool(
                        provider=provider,
                        parent_bus=bus,
                        parent_run_id=run_id,
                        permission_manager=self._permission_manager,
                        max_steps=self._config.agent.max_steps,
                        task_registry=self._task_registry,
                        runs_dir=runs_dir,
                        session_id=session_id,
                        depth=0,
                        model=self._config.llm.default_model,
                        workspace=workspace,
                        sandbox_spec=sandbox_spec,
                    )
                )
            if _ok("agent_result"):
                registry.register(AgentResultTool(self._task_registry))
        if self._mcp_manager is not None:
            for mcp_tool in self._mcp_manager.get_tools():
                if _ok(mcp_tool.name):
                    registry.register(mcp_tool)
        return registry

    # 执行 agent run 并返回 RunOutcome（含最终文字结果）
    async def run_and_capture(
        self,
        goal: str,
        *,
        run_id: str | None = None,
        session: Session | None = None,
        store: SessionStore | None = None,
        system_prompt_override: str | None = None,
        tool_whitelist: list[str] | None = None,
    ) -> RunOutcome:
        run_id = run_id or new_run_id()
        if session is not None and store is not None:
            run_path = store.runs_dir(session.id) / run_id
            history = store.read_messages(session.id)
            notes = store.read_notes(session.id)
        else:
            run_path = self._runs_dir / run_id
            history = [{"role": "user", "content": goal}]
            notes = ""
        run_path.mkdir(parents=True, exist_ok=True)

        # D1 sandbox：sandbox 档在装配期 fail-fast——载体不可用直接抛错，
        # 绝不允许静默降级为非沙箱执行（安全档位的硬边界）
        sandbox_spec: SandboxSpec | None = None
        if self._config.permission.mode == "sandbox":
            from kama_claude.core.tools.sandbox import ensure_sandbox_available

            sandbox_spec = SandboxSpec(
                carrier=self._config.permission.sandbox_carrier,
                wsl_distro=self._config.permission.sandbox_wsl_distro,
                docker_image=self._config.permission.sandbox_docker_image,
            )
            ensure_sandbox_available(sandbox_spec)

        # 会话绑定的 workspace：文件系统工具与项目上下文都以它为根；None 保持 daemon cwd 语义
        workspace = (
            resolve_workspace(session.workspace_path) if session is not None else None
        )

        global_ctx = load_context_file(Path("~/.kama/context.md").expanduser())
        project_ctx = load_context_file(
            (workspace or Path.cwd()) / ".kama" / "context.md"
        )

        bus = self._bus if self._bus is not None else EventBus()
        for h in self._extra_handlers:
            bus.subscribe(h)

        # token 消耗统计：订阅 llm.usage 累加 run 级总量（run.finished 汇总携带），
        # bus 可能为 daemon 共享，run 结束后必须退订，避免跨 run 泄漏订阅者
        usage_totals = {"input": 0, "output": 0, "cache_read": 0, "cache_create": 0}

        # 仅累加当前 run 的 LLM 用量事件，避免共享总线上的子 run 污染汇总
        async def _accumulate_usage(event: BaseModel) -> None:
            if isinstance(event, LlmUsageEvent) and event.run_id == run_id:
                usage_totals["input"] += event.input_tokens
                usage_totals["output"] += event.output_tokens
                usage_totals["cache_read"] += event.cache_read_input_tokens
                usage_totals["cache_create"] += event.cache_creation_input_tokens

        bus.subscribe(_accumulate_usage)

        # Planning State：挂到 bus 上旁路发布 plan.*/task.* 事件，并渲染进 system prompt
        plan_manager = PlanManager(run_path / ".tasks", bus=bus, run_id=run_id)

        # Action Semantics（Phase 3）：默认开启的纯记录协作者；关闭时 None（零开销零行为差异）。
        # 只记录：不设阈值、不干预，run 结束时经 semantics.snapshot 旁路事件落盘供 Eval 对账。
        semantics_tracker = (
            ActionSemanticsTracker() if self._config.actions.enabled else None
        )

        context = ExecutionContext(
            run_id=run_id,
            goal=goal,
            max_steps=self._config.agent.max_steps,
            model=self._config.llm.default_model,
            prefill_messages=history,
            session_notes=notes,
            global_context=global_ctx,
            project_context=project_ctx,
            environment_context=build_environment_context(workspace),
            system_prompt_override=system_prompt_override,
            long_task_discipline=self._config.agent.long_task_discipline,
            plan_renderer=plan_manager.render_plan,
        )
        prefill_len = len(history)

        # git checkpoints（D3）：开关开启时装配里程碑提交协作者；
        # 提交目标以会话 workspace 为根，None 保持 daemon cwd 语义（同文件工具）
        checkpoint_committer = (
            CheckpointCommitter(workspace, bus=bus)
            if self._config.agent.auto_commit_checkpoints
            else None
        )

        async with EventWriter(run_path / "events.jsonl") as writer:
            writer.subscribe(bus)
            await bus.publish(RunStartedEvent(run_id=run_id, goal=goal, ts=_now()))

            cancelled = False
            try:
                provider: LLMProvider = self._provider or make_provider(
                    self._config.llm.default_model
                )
                session_id_str = session.id if session is not None else ""
                child_runs_dir = (
                    store.runs_dir(session.id)
                    if session is not None and store is not None
                    else self._runs_dir
                )
                registry = self._build_registry(
                    plan_manager,
                    session=session,
                    store=store,
                    run_id=run_id,
                    provider=provider,
                    bus=bus,
                    child_runs_dir=child_runs_dir,
                    session_id=session_id_str,
                    tool_whitelist=tool_whitelist,
                    workspace=workspace,
                    sandbox_spec=sandbox_spec,
                )
                session_dir = (
                    store.session_dir(session.id)
                    if session is not None and store is not None
                    else run_path
                )
                compactor = Compactor(bus, session_dir, session_id_str)
                loop = AgentLoop(
                    provider, registry, bus,
                    permission_manager=self._permission_manager,
                    compactor=compactor,
                    compact_threshold=self._config.compaction.auto_threshold,
                    session_id=session_id_str,
                    semantics_tracker=semantics_tracker,
                    parallel_reads=self._config.agent.parallel_reads,
                    verify_reminder=self._config.agent.verify_reminder,
                    verify_before_end=self._config.agent.verify_before_end,
                    task_registry=(
                        self._task_registry
                        if self._config.agent.subagent_notify
                        else None
                    ),
                    loop_guard=(
                        RepetitionGuard()
                        if self._config.agent.doom_loop_reminder
                        else None
                    ),
                    session_end_ritual=self._config.agent.session_end_ritual,
                    checkpoint_committer=checkpoint_committer,
                )
                await loop.run(context)
            except asyncio.CancelledError:
                cancelled = True
                if not context.is_done():
                    context.mark_failed("cancelled")
            except Exception:
                logging.getLogger(__name__).exception(
                    "agent run failed run_id=%s step=%d", run_id, context.step
                )
                if not context.is_done():
                    context.mark_failed("runtime_error")

            # 语义快照（Phase 3）：run 结束时发一条旁路事件供观测与 Eval 对账。
            # 刻意发布在 run.finished **之前**：既有测试锁定 run.finished 是事件流末尾，
            # snapshot 作为额外追加事件不得改变原始事件的相对次序。
            # 只观测不参与决策（用途边界见 core/actions/snapshot.py 模块 docstring）。
            if semantics_tracker is not None:
                await bus.publish(
                    SemanticsSnapshotEvent(
                        run_id=run_id,
                        snapshot=semantics_tracker.snapshot(),
                        ts=_now(),
                    )
                )

            await bus.publish(
                RunFinishedEvent(
                    run_id=run_id,
                    status=context.status,
                    reason=context.reason,
                    steps=context.step,
                    input_tokens=usage_totals["input"],
                    output_tokens=usage_totals["output"],
                    cache_read_input_tokens=usage_totals["cache_read"],
                    cache_creation_input_tokens=usage_totals["cache_create"],
                    ts=_now(),
                )
            )
            bus.unsubscribe(_accumulate_usage)

        if session is not None and store is not None:
            if context.compaction_count > 0:
                # 自动压缩已整体替换消息列表：旧线程与新列表不再是"前缀"关系，
                # 以压缩后状态重写会话线程（write_compacted 自动留 .bak 备份）
                store.write_compacted(session.id, context.messages)
            else:
                store.append_messages(session.id, context.messages[prefill_len:], run_id=run_id)

        if cancelled:
            raise asyncio.CancelledError()

        return RunOutcome(
            status=context.status,
            result=context.result,
            reason=context.reason,
        )
