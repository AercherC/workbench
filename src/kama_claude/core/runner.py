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
from pathlib import Path

from kama_claude.core.actions.snapshot import SemanticsSnapshotEvent
from kama_claude.core.actions.tracker import ActionSemanticsTracker
from kama_claude.core.bus.events import RunStartedEvent
from kama_claude.core.cancellation import CancellationAuthority
from kama_claude.core.compact.compactor import Compactor
from kama_claude.core.config import KamaConfig
from kama_claude.core.context import ExecutionContext, build_environment_context
from kama_claude.core.events.bus import EventBus, EventHandler
from kama_claude.core.events.observer import Observer
from kama_claude.core.events.writer import EventWriter
from kama_claude.core.llm import make_provider
from kama_claude.core.llm.base import LLMProvider
from kama_claude.core.loop import AgentLoop
from kama_claude.core.loop_guard import RepetitionGuard
from kama_claude.core.mcp.server import McpServerManager
from kama_claude.core.memory.loader import load_context_file
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.run_events import (
    _create_usage_accumulator,
    _finalize_terminal_event,
    _has_run_finished,
    _now,
)
from kama_claude.core.run_state import (
    ExecutionPhase,
    load_terminal_reconciliation_states,
    parse_pending_tool_calls,
    read_execution_phase,
    read_run_checkpoint,
    write_run_checkpoint,
)
from kama_claude.core.runs import RUNS_DIR, new_run_id
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore
from kama_claude.core.subagent.registry import BackgroundTaskRegistry
from kama_claude.core.subagent.tool import AgentResultTool, SpawnAgentTool
from kama_claude.core.task.plan_manager import PlanManager
from kama_claude.core.test_faults import crash_if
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
from kama_claude.core.tools.workspace import (
    WorkspaceBindingError,
    require_workspace,
    validate_workspace_binding,
)


@dataclass
class RunOutcome:
    """封装一次 Agent run 的最终状态、文本结果和结束原因。"""

    status: str
    result: str
    reason: str | None


def _commit_session_messages(
    store: SessionStore,
    session_id: str,
    context: ExecutionContext,
    *,
    new_message_start: int,
    run_id: str,
) -> None:
    """持久化当前 run 的消息；调用方显式提供历史与新消息的分界。"""
    if context.compaction_count > 0:
        # 压缩会改变消息前缀关系，因此必须以压缩后的完整状态重写线程。
        store.write_compacted(session_id, context.messages)
    else:
        store.append_messages(
            session_id,
            context.messages[new_message_start:],
            run_id=run_id,
        )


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
        observer: Observer | None = None,
    ) -> None:
        self._config = config
        self._bus = bus
        self._provider = provider
        self._extra_handlers: list[EventHandler] = extra_handlers or []
        self._runs_dir = runs_dir or RUNS_DIR
        self._permission_manager = permission_manager
        self._mcp_manager = mcp_manager
        # 可选的旁路 Observer 消费同一个 run 级 Tracker，避免两套验证账本分叉。
        self._observer = observer
        # 跨 run 共享的后台 subagent 任务注册表
        self._task_registry = BackgroundTaskRegistry()

    # 启动时收敛已完成但缺少 run.finished 的 run，不重新进入 AgentLoop 或执行任何工具
    async def reconcile_terminal_runs(self, sessions_root: Path) -> int:
        bus = self._bus if self._bus is not None else EventBus()
        reconciled = 0
        for state in load_terminal_reconciliation_states(sessions_root):
            checkpoint_path = Path(str(state["checkpoint_path"]))
            events_path = Path(str(state["events_path"]))
            run_id = str(state["run_id"])
            await _finalize_terminal_event(
                bus,
                checkpoint_path,
                events_path,
                run_id=run_id,
                status=str(state["status"]),
                reason=(state["reason"] if isinstance(state.get("reason"), str) else None),
                steps=int(state["steps"]),
            )
            if _has_run_finished(events_path):
                reconciled += 1
        return reconciled

    # 将恢复前置失败写入 run_state 并广播唯一 run.finished，供 CLI/TUI 看到明确原因。
    async def _finish_recovery_failure(
        self,
        request: dict[str, object],
        *,
        session: Session,
        store: SessionStore,
        reason: str,
        checkpoint_path: Path | None = None,
        context: ExecutionContext | None = None,
        tool_whitelist: list[str] | None = None,
    ) -> RunOutcome:
        run_id = str(request.get("run_id", ""))
        if context is not None and checkpoint_path is not None:
            context.mark_failed(reason)
            try:
                write_run_checkpoint(
                    checkpoint_path,
                    context,
                    [],
                    phase="run_failed",
                    tool_whitelist=tool_whitelist,
                )
            except OSError:
                logging.getLogger(__name__).exception(
                    "cannot persist recovery failure path=%s", checkpoint_path
                )

        run_path = store.runs_dir(session.id) / run_id
        events_path = run_path / "events.jsonl"
        bus = self._bus if self._bus is not None else EventBus()
        await _finalize_terminal_event(
            bus,
            checkpoint_path or run_path / "run_state.json",
            events_path,
            run_id=run_id,
            status="failed",
            reason=reason,
            steps=context.step if context is not None else 0,
        )
        return RunOutcome(status="failed", result="", reason=reason)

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
    ) -> ToolRegistry:
        allowed: set[str] | None = set(tool_whitelist) if tool_whitelist else None

        def _ok(name: str) -> bool:
            return allowed is None or name in allowed

        registry = ToolRegistry(workspace_root=workspace)
        # 读状态注册表：read/write/edit 三个工具共享一份 run 级指纹，支撑乐观并发校验
        file_state = FileStateRegistry()
        # 文件系统工具统一以会话 workspace 为相对路径根；None 时维持 daemon cwd 语义
        for t in [
            ReadFileTool(workspace, file_state),
            BashTool(workspace),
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

        # 会话绑定的 workspace：显式路径严格解析，失效时不再回落到 daemon cwd
        workspace = require_workspace(session.workspace_path) if session is not None else None

        global_ctx = load_context_file(Path("~/.kama/context.md").expanduser())
        project_ctx = load_context_file(
            (workspace or Path.cwd()) / ".kama" / "context.md"
        )

        bus = self._bus if self._bus is not None else EventBus()
        for h in self._extra_handlers:
            bus.subscribe(h)

        # token 消耗统计：订阅 llm.usage 累加 run 级总量（run.finished 汇总携带），
        # bus 可能为 daemon 共享，run 结束后必须退订，避免跨 run 泄漏订阅者
        usage_totals, accumulate_usage = _create_usage_accumulator(run_id)
        bus.subscribe(accumulate_usage)

        # Planning State：active plan 属于 session，跨 run 复用同一份状态并继续旁路发布事件。
        plan_path = (
            store.session_dir(session.id) if session is not None and store is not None else run_path
        ) / ".tasks"
        plan_manager = PlanManager(plan_path, bus=bus, run_id=run_id)

        # Action Semantics（Phase 3）：默认开启的纯记录协作者；关闭时 None（零开销零行为差异）。
        # 只记录：不设阈值、不干预，run 结束时经 semantics.snapshot 旁路事件落盘供 Eval 对账。
        semantics_tracker = (
            ActionSemanticsTracker(workspace=workspace)
            if self._config.actions.enabled
            else None
        )
        if self._observer is not None and semantics_tracker is not None:
            self._observer.bind_tracker(run_id, semantics_tracker)

        context = ExecutionContext(
            run_id=run_id,
            goal=goal,
            max_steps=self._config.agent.max_steps,
            model=self._config.llm.default_model,
            prefill_messages=history,
            session_notes=notes,
            global_context=global_ctx,
            project_context=project_ctx,
            workspace_root=workspace,
            environment_context=build_environment_context(workspace),
            system_prompt_override=system_prompt_override,
            long_task_discipline=self._config.agent.long_task_discipline,
            plan_renderer=plan_manager.render_plan,
        )
        prefill_len = len(history)

        async with EventWriter(run_path / "events.jsonl") as writer:
            writer.subscribe(bus)
            await bus.publish(RunStartedEvent(run_id=run_id, goal=goal, ts=_now()))

            cancelled = False
            # 当前 run 的取消事实只在本次 runner 生命周期内有效。
            cancellation = CancellationAuthority()
            deferred_terminal = False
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
                )
                validate_workspace_binding(
                    workspace,
                    session,
                    registry.tool_context,
                    execution_context=context,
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
                    workspace=workspace,
                    checkpoint_path=run_path / "run_state.json",
                    tool_whitelist=tool_whitelist,
                    cancellation=cancellation,
                )
                await loop.run(context)
                # provider 或工具若吞掉 task cancellation，提交终态前仍要让取消获胜。
                if not cancellation.may_commit():
                    raise asyncio.CancelledError()
                # 测试专用 W7 故障点：step_finished 已由 AgentLoop 写盘，但终态事件尚未发布。
                crash_if("after_step_finished_before_run_finished")
            except asyncio.CancelledError:
                cancellation.accept()
                cancelled = True
                deferred_terminal = (
                    self._permission_manager is not None
                    and self._permission_manager.defer_run_terminal(run_id)
                )
                if not deferred_terminal and self._permission_manager is not None:
                    self._permission_manager.cancel_run(run_id)
                if not deferred_terminal:
                    context.mark_failed("cancelled")
                if not deferred_terminal:
                    try:
                        cancelled_checkpoint = read_run_checkpoint(run_path / "run_state.json")
                        cancelled_pending = parse_pending_tool_calls(
                            cancelled_checkpoint.get("pending_tool_calls", [])
                            if cancelled_checkpoint is not None
                            else []
                        )
                        cancelled_phase = (
                            read_execution_phase(cancelled_checkpoint)
                            if cancelled_checkpoint is not None
                            else None
                        )
                        write_run_checkpoint(
                            run_path / "run_state.json",
                            context,
                            cancelled_pending,
                            phase="run_failed",
                            execution_phase=cancelled_phase,
                            tool_whitelist=tool_whitelist,
                        )
                    except OSError:
                        logging.getLogger(__name__).exception(
                            "cannot persist cancelled run path=%s", run_path / "run_state.json"
                        )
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
            if not deferred_terminal and semantics_tracker is not None:
                await bus.publish(
                    SemanticsSnapshotEvent(
                        run_id=run_id,
                        snapshot=semantics_tracker.snapshot(),
                        ts=_now(),
                    )
                )

            if not deferred_terminal:
                await _finalize_terminal_event(
                    bus,
                    run_path / "run_state.json",
                    run_path / "events.jsonl",
                    run_id=run_id,
                    status=context.status,
                    reason=context.reason,
                    steps=context.step,
                    usage_totals=usage_totals,
                    writer_active=True,
                )
            bus.unsubscribe(accumulate_usage)

        if not deferred_terminal and session is not None and store is not None:
            _commit_session_messages(
                store,
                session.id,
                context,
                new_message_start=prefill_len,
                run_id=run_id,
            )

        if cancelled:
            raise asyncio.CancelledError()

        return RunOutcome(
            status=context.status,
            result=context.result,
            reason=context.reason,
        )

    # 从 run_state.json 恢复同一步未完成的工具调用，再继续正常 loop；不重新请求模型
    async def resume_pending_permission(
        self,
        request: dict[str, object],
        *,
        session: Session,
        store: SessionStore,
    ) -> RunOutcome:
        """恢复 Core 重启前的上下文和 tool_use，保证已完成工具不重放。"""
        checkpoint_raw = request.get("checkpoint_path")
        checkpoint_path = Path(str(checkpoint_raw)) if checkpoint_raw else None
        if checkpoint_path is None:
            return await self._finish_recovery_failure(
                request,
                session=session,
                store=store,
                reason="recovery_state_corrupt",
            )
        checkpoint = read_run_checkpoint(checkpoint_path)
        if checkpoint is None:
            return await self._finish_recovery_failure(
                request,
                session=session,
                store=store,
                reason="recovery_state_corrupt",
                checkpoint_path=checkpoint_path,
            )

        run_id = str(checkpoint["run_id"])
        request_run_id = str(request.get("run_id", ""))
        request_session_id = str(request.get("session_id", ""))
        if request_run_id and request_run_id != run_id:
            return await self._finish_recovery_failure(
                request,
                session=session,
                store=store,
                reason="recovery_state_corrupt",
                checkpoint_path=checkpoint_path,
            )
        if request_session_id and request_session_id != session.id:
            return await self._finish_recovery_failure(
                request,
                session=session,
                store=store,
                reason="recovery_state_corrupt",
                checkpoint_path=checkpoint_path,
            )
        pending_tool_calls = parse_pending_tool_calls(checkpoint["pending_tool_calls"])
        tool_use_id = str(request.get("tool_use_id", ""))
        if not any(call.id == tool_use_id for call in pending_tool_calls):
            return await self._finish_recovery_failure(
                request,
                session=session,
                store=store,
                reason="recovery_state_corrupt",
                checkpoint_path=checkpoint_path,
            )
        run_path = store.runs_dir(session.id) / run_id
        history = store.read_messages(session.id)
        messages = [dict(message) for message in checkpoint["messages"]]

        # workspace 校验失败也要把原 checkpoint 标成 failed，保证恢复失败可持久化可见
        def _workspace_failure_context() -> ExecutionContext:
            failure_context = ExecutionContext(
                run_id=run_id,
                goal=str(checkpoint.get("goal", "")),
                max_steps=int(checkpoint.get("max_steps", self._config.agent.max_steps)),
                model=str(checkpoint.get("model", self._config.llm.default_model)),
                prefill_messages=messages,
                # 目录已失效时仍保留原始绑定证据，不能用 daemon cwd 或 None 覆盖它
                workspace_root=(
                    Path(session.workspace_path) if session.workspace_path is not None else None
                ),
            )
            failure_context.step = int(checkpoint.get("step", 0))
            return failure_context

        try:
            workspace = require_workspace(session.workspace_path)
        except WorkspaceBindingError:
            return await self._finish_recovery_failure(
                request,
                session=session,
                store=store,
                reason="recovery_workspace_missing",
                checkpoint_path=checkpoint_path,
                context=_workspace_failure_context(),
            )
        checkpoint_workspace_raw = checkpoint.get("workspace_path")
        if checkpoint_workspace_raw is not None:
            try:
                checkpoint_workspace = require_workspace(str(checkpoint_workspace_raw))
            except WorkspaceBindingError:
                return await self._finish_recovery_failure(
                    request,
                    session=session,
                    store=store,
                    reason="recovery_workspace_binding_error",
                    checkpoint_path=checkpoint_path,
                    context=_workspace_failure_context(),
                )
            if checkpoint_workspace != workspace:
                return await self._finish_recovery_failure(
                    request,
                    session=session,
                    store=store,
                    reason="recovery_workspace_binding_error",
                    checkpoint_path=checkpoint_path,
                    context=_workspace_failure_context(),
                )
        # 恢复 run 时沿用 session 级 active plan，避免 task_update 找不到旧 task_id。
        plan_manager = PlanManager(
            store.session_dir(session.id) / ".tasks", bus=self._bus, run_id=run_id
        )
        context = ExecutionContext(
            run_id=run_id,
            goal=str(checkpoint.get("goal", "")),
            max_steps=int(checkpoint.get("max_steps", self._config.agent.max_steps)),
            model=str(checkpoint.get("model", self._config.llm.default_model)),
            prefill_messages=messages,
            session_notes=str(checkpoint.get("session_notes", "")),
            global_context=str(checkpoint.get("global_context", "")),
            project_context=str(checkpoint.get("project_context", "")),
            workspace_root=workspace,
            environment_context=str(checkpoint.get("environment_context", "")),
            system_prompt_override=checkpoint.get("system_prompt_override"),
            long_task_discipline=bool(checkpoint.get("long_task_discipline", False)),
            plan_renderer=plan_manager.render_plan,
        )
        context.step = int(checkpoint.get("step", 0))
        context.compaction_count = int(checkpoint.get("compaction_count", 0))
        context.last_compaction_total = int(checkpoint.get("last_compaction_total", 0))
        context.status = "running"
        execution_phase = read_execution_phase(checkpoint)
        if execution_phase == ExecutionPhase.EXECUTING:
            # EXECUTING 之后无法证明副作用是否发生，恢复只能显式失败而不能重放。
            context.mark_failed("execution_outcome_unknown")
            pending_tool_calls = []
            try:
                write_run_checkpoint(
                    checkpoint_path,
                    context,
                    [],
                    phase="run_failed",
                    tool_whitelist=(
                        [str(name) for name in checkpoint.get("tool_whitelist", [])]
                        if isinstance(checkpoint.get("tool_whitelist"), list)
                        else None
                    ),
                )
            except OSError:
                logging.getLogger(__name__).exception(
                    "cannot persist failed recovery state path=%s", checkpoint_path
                )
        elif execution_phase == ExecutionPhase.RESULT_SAVED:
            # 结果已经进入 checkpoint messages，跳过当前调用后继续请求下一步。
            pending_tool_calls = pending_tool_calls[1:]
        elif execution_phase == ExecutionPhase.WAITING_PERMISSION:
            # 等待审批的检查点由 PermissionManager 接管；误入执行恢复时只失败，不请求模型。
            context.mark_failed("runtime_error")
            pending_tool_calls = []

        bus = self._bus if self._bus is not None else EventBus()
        # 恢复阶段创建全新账本，只统计恢复后的模型调用。
        usage_totals, accumulate_usage = _create_usage_accumulator(run_id)
        bus.subscribe(accumulate_usage)
        provider: LLMProvider = self._provider or make_provider(self._config.llm.default_model)
        registry = self._build_registry(
            plan_manager,
            session=session,
            store=store,
            run_id=run_id,
            provider=provider,
            bus=bus,
            child_runs_dir=store.runs_dir(session.id),
            session_id=session.id,
            tool_whitelist=(
                [str(name) for name in checkpoint.get("tool_whitelist", [])]
                if isinstance(checkpoint.get("tool_whitelist"), list)
                else None
            ),
            workspace=workspace,
        )
        try:
            validate_workspace_binding(
                workspace,
                session,
                registry.tool_context,
                execution_context=context,
            )
        except WorkspaceBindingError:
            return await self._finish_recovery_failure(
                request,
                session=session,
                store=store,
                reason="recovery_workspace_binding_error",
                checkpoint_path=checkpoint_path,
                context=context,
            )
        if any(registry.get(call.name) is None for call in pending_tool_calls):
            return await self._finish_recovery_failure(
                request,
                session=session,
                store=store,
                reason="recovery_tool_unavailable",
                checkpoint_path=checkpoint_path,
                context=context,
                tool_whitelist=(
                    [str(name) for name in checkpoint.get("tool_whitelist", [])]
                    if isinstance(checkpoint.get("tool_whitelist"), list)
                    else None
                ),
            )
        semantics_tracker = (
            ActionSemanticsTracker(workspace=workspace)
            if self._config.actions.enabled
            else None
        )
        if self._observer is not None and semantics_tracker is not None:
            self._observer.bind_tracker(run_id, semantics_tracker)
        # 恢复 run 也拥有独立取消事实，不能借用其他 run 的生命周期状态。
        cancellation = CancellationAuthority()
        loop = AgentLoop(
            provider,
            registry,
            bus,
            permission_manager=self._permission_manager,
            compactor=Compactor(bus, store.session_dir(session.id), session.id),
            compact_threshold=self._config.compaction.auto_threshold,
            session_id=session.id,
            semantics_tracker=semantics_tracker,
            parallel_reads=self._config.agent.parallel_reads,
            verify_reminder=self._config.agent.verify_reminder,
            verify_before_end=self._config.agent.verify_before_end,
            task_registry=self._task_registry if self._config.agent.subagent_notify else None,
            loop_guard=RepetitionGuard() if self._config.agent.doom_loop_reminder else None,
            session_end_ritual=self._config.agent.session_end_ritual,
            workspace=workspace,
            checkpoint_path=checkpoint_path,
            tool_whitelist=(
                [str(name) for name in checkpoint.get("tool_whitelist", [])]
                if isinstance(checkpoint.get("tool_whitelist"), list)
                else None
            ),
            cancellation=cancellation,
        )

        async with EventWriter(run_path / "events.jsonl") as writer:
            writer.subscribe(bus)
            cancelled = False
            try:
                await loop.resume_pending(context, pending_tool_calls)
                if not cancellation.may_commit():
                    raise asyncio.CancelledError()
            except asyncio.CancelledError:
                cancellation.accept()
                cancelled = True
                context.mark_failed("cancelled")
                try:
                    cancelled_pending = parse_pending_tool_calls(
                        checkpoint.get("pending_tool_calls", [])
                    )
                    cancelled_phase = read_execution_phase(checkpoint)
                    write_run_checkpoint(
                        checkpoint_path,
                        context,
                        cancelled_pending,
                        phase="run_failed",
                        execution_phase=cancelled_phase,
                        tool_whitelist=(
                            [str(name) for name in checkpoint.get("tool_whitelist", [])]
                            if isinstance(checkpoint.get("tool_whitelist"), list)
                            else None
                        ),
                    )
                except OSError:
                    logging.getLogger(__name__).exception(
                        "cannot persist cancelled recovered run path=%s", checkpoint_path
                    )
            except Exception:
                logging.getLogger(__name__).exception(
                    "resumed agent run failed run_id=%s step=%d", run_id, context.step
                )
                if not context.is_done():
                    context.mark_failed("runtime_error")
            if semantics_tracker is not None:
                await bus.publish(
                    SemanticsSnapshotEvent(
                        run_id=run_id,
                        snapshot=semantics_tracker.snapshot(),
                        ts=_now(),
                    )
                )
            await _finalize_terminal_event(
                bus,
                checkpoint_path,
                run_path / "events.jsonl",
                run_id=run_id,
                status=context.status,
                reason=context.reason,
                steps=context.step,
                usage_totals=usage_totals,
                writer_active=True,
            )
        bus.unsubscribe(accumulate_usage)
        _commit_session_messages(
            store,
            session.id,
            context,
            new_message_start=len(history),
            run_id=run_id,
        )
        if cancelled:
            raise asyncio.CancelledError()
        return RunOutcome(status=context.status, result=context.result, reason=context.reason)
