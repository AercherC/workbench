"""
Core 后台应用。

职责：系统组合根与 IPC 命令中心，负责装配所有核心服务。
架构位置：位于 Core 核心运行层，连接 IPC 服务、Agent 执行循环及各领域组件。
主要流程：加载配置和 Provider，注册命令处理器，启动 Socket 服务，并协调会话、权限、MCP 与退出清理。
"""

from __future__ import annotations

import asyncio
import datetime
import fnmatch
import json
import logging
import os
import signal
import sys
import time
from pathlib import Path
from typing import Any

import kama_claude
from kama_claude.core.bus.commands import (
    AgentRunCommand,
    AgentRunResult,
    CheckpointEntry,
    ConfigGetCommand,
    ConfigGetResult,
    EventSubscribeCommand,
    EventSubscribeResult,
    PendingPermission,
    PermissionModeGetCommand,
    PermissionModeGetResult,
    PermissionModeSetCommand,
    PermissionModeSetResult,
    PermissionPendingCommand,
    PermissionPendingResult,
    PermissionRespondCommand,
    PermissionRespondResult,
    PongResult,
    SessionCloseCommand,
    SessionCloseResult,
    SessionCompactCommand,
    SessionCompactResult,
    SessionCreateCommand,
    SessionCreateResult,
    SessionGetHistoryCommand,
    SessionGetHistoryResult,
    SessionListCommand,
    SessionListResult,
    SessionResumeCommand,
    SessionResumeResult,
    SessionSendMessageCommand,
    SessionSendMessageResult,
    SessionSummary,
    WorkspaceCheckpointsCommand,
    WorkspaceCheckpointsResult,
    WorkspaceRewindCommand,
    WorkspaceRewindResult,
)
from kama_claude.core.bus.envelope import EventPushEnvelope, HandlerError
from kama_claude.core.checkpoints import list_checkpoints, rewind_to_checkpoint
from kama_claude.core.config import KamaConfig, get_config
from kama_claude.core.events.activity import ActivityTranslator
from kama_claude.core.events.bus import EventBus
from kama_claude.core.events.observer import Observer
from kama_claude.core.llm import make_provider
from kama_claude.core.logging_setup import setup_logging
from kama_claude.core.mcp.server import McpServerManager
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.permissions.policy import PermissionMode
from kama_claude.core.runner import AgentRunner
from kama_claude.core.runs import new_run_id
from kama_claude.core.session import SessionManager, SessionStore
from kama_claude.core.tools.workspace import WorkspaceBindingError, require_workspace
from kama_claude.core.transport.ipc_broadcaster import IpcEventBroadcaster
from kama_claude.core.transport.socket_server import SocketServer, get_connection_writer

logger = logging.getLogger(__name__)

# 解析并确保会话根目录存在；无法创建时给出明确原因后退出，避免换机器时因路径不存在而崩溃
def _ensure_sessions_dir(root: Path) -> Path:
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SystemExit(
            f"Cannot create sessions directory '{root}': {exc}. "
            "Set KAMA_SESSIONS_DIR or core.sessions_dir in config.toml to a writable path."
        ) from exc
    return root



def _infer_provider(model: str) -> str:
    """从模型名推断 provider（与 llm/__init__.make_provider 的启发式保持一致）。"""
    m = (model or "").lower()
    if m.startswith("claude"):
        return "Anthropic"
    if m.startswith(("qwen", "deepseek", "modelscope")):
        return "ModelScope"
    return "OpenAI"


def _api_key_present(provider: str) -> bool:
    """判断对应 provider 的环境变量里是否存在 API Key（不读取/不回传明文）。"""
    if provider == "Anthropic":
        return bool(os.environ.get("ANTHROPIC_API_KEY"))
    if provider == "ModelScope":
        return bool(os.environ.get("MODELSCOPE_API_KEY") or os.environ.get("DASHSCOPE_API_KEY"))
    return bool(os.environ.get("OPENAI_API_KEY"))


class CoreApp:
    """kama-core 守护进程本体：持有事件总线、会话/权限/MCP 等子组件，
    注册全部 IPC 命令 handler，并驱动 TCP 服务器对外提供服务。"""

    def __init__(self) -> None:
        self._start_time = time.monotonic()
        self._bus = EventBus()
        self._broadcaster: IpcEventBroadcaster | None = None
        self._config: KamaConfig | None = None
        self._running_runs: set[asyncio.Task[Any]] = set()
        self._sessions: SessionManager | None = None
        self._permission_manager: PermissionManager | None = None
        self._mcp_manager: McpServerManager | None = None
        self._sessions_root: Path | None = None
        self._store: SessionStore | None = None

    # 处理 core.ping 请求，返回服务版本、运行时长和接收时间
    async def _ping_handler(self, params: dict[str, Any]) -> PongResult:
        client = params.get("client", "unknown")
        logger.debug("ping from %s", client)
        return PongResult(
            server_version=kama_claude.__version__,
            uptime_ms=int((time.monotonic() - self._start_time) * 1000),
            received_at=datetime.datetime.now(datetime.UTC).isoformat(),
        )

    # 启动一次 agent run：异步创建 AgentRunner 并立即返回 run_id
    async def _agent_run_handler(self, params: dict[str, Any]) -> AgentRunResult:
        assert self._sessions is not None
        cmd = AgentRunCommand.model_validate(params)
        session = await self._sessions.create(
            mode="one_shot",
            title=cmd.goal[:40],
            workspace_path=cmd.workspace_path,
        )
        # profile 必须在启动后台 run 前安装，避免第一个工具调用抢先进入旧的默认 ASK。
        assert self._permission_manager is not None
        self._permission_manager.set_mode(session.id, cmd.permission_mode)
        self._permission_manager.set_interaction(session.id, cmd.permission_interaction)
        run_id = new_run_id()
        run_task = asyncio.create_task(
            self._sessions.send_message(session.id, cmd.goal, run_id=run_id)
        )
        self._running_runs.add(run_task)
        run_task.add_done_callback(self._running_runs.discard)
        return AgentRunResult(run_id=run_id)

    # 解析会话绑定的 workspace；显式路径失效时返回结构化错误而非回退 daemon cwd
    def _session_workspace(self, session_id: str) -> Path | None:
        assert self._sessions is not None
        raw = self._sessions.workspace_path(session_id)
        try:
            return require_workspace(raw)
        except WorkspaceBindingError as exc:
            raise HandlerError(
                -32013,
                f"workspace_binding_error: {exc}",
            ) from exc

    # 列出会话工作区内的 kama checkpoint（D3 /rewind 数据面）
    async def _workspace_checkpoints_handler(
        self, params: dict[str, Any]
    ) -> WorkspaceCheckpointsResult:
        cmd = WorkspaceCheckpointsCommand.model_validate(params)
        workspace = self._session_workspace(cmd.session_id)
        items = await list_checkpoints(workspace, limit=cmd.limit)
        return WorkspaceCheckpointsResult(
            workspace=str(workspace or Path.cwd()),
            checkpoints=[
                CheckpointEntry(sha=c.sha, short=c.short, message=c.message) for c in items
            ],
        )

    # 回退会话工作区到指定 checkpoint（reset --hard，仅文件产物），
    # 并向 thread 注入回退说明供下一次 run 感知；运行中的 run 与 rewind 并发未加锁
    # （v0 边界：TUI 仅在空闲态提供入口，handler 侧不做忙判定）
    async def _workspace_rewind_handler(self, params: dict[str, Any]) -> WorkspaceRewindResult:
        assert self._store is not None
        cmd = WorkspaceRewindCommand.model_validate(params)
        workspace = self._session_workspace(cmd.session_id)
        try:
            target = await rewind_to_checkpoint(workspace, cmd.sha)
        except (ValueError, RuntimeError) as exc:
            logger.warning("workspace.rewind rejected: %s", exc)
            return WorkspaceRewindResult(rewound=False, error=str(exc))
        note = (
            f"[kama rewind] 工作区已回退到检查点 {target.short}（{target.message}）。"
            "之后的操作请以磁盘现状为准；bash 的外部副作用不在回退范围内。"
        )
        self._store.append_message(cmd.session_id, "user", note)
        logger.info("workspace.rewind: %s -> %s", cmd.session_id, target.short)
        return WorkspaceRewindResult(rewound=True, short=target.short, message=target.message)

    # 创建 chat 或 one_shot session，并返回 session_id
    async def _session_create_handler(self, params: dict[str, Any]) -> SessionCreateResult:
        assert self._sessions is not None
        cmd = SessionCreateCommand.model_validate(params)
        session = await self._sessions.create(
            mode=cmd.mode, title=cmd.title, workspace_path=cmd.workspace_path
        )
        return SessionCreateResult(session_id=session.id, status=session.status)

    # 返回新存储目录中的历史聊天会话，供 TUI 启动时选择。
    async def _session_list_handler(self, params: dict[str, Any]) -> SessionListResult:
        assert self._sessions is not None
        SessionListCommand.model_validate(params)
        sessions = [
            SessionSummary(
                session_id=session.id,
                title=session.title,
                status=session.status,
                updated_at=session.updated_at,
            )
            for session in self._sessions.list_sessions()
        ]
        return SessionListResult(sessions=sessions)

    # 从磁盘恢复指定会话，使后续消息继续使用原有 thread 历史。
    async def _session_resume_handler(self, params: dict[str, Any]) -> SessionResumeResult:
        assert self._sessions is not None
        cmd = SessionResumeCommand.model_validate(params)
        session = await self._sessions.resume(cmd.session_id)
        return SessionResumeResult(session_id=session.id, status=session.status)

    # 向 session 发送一条用户消息：立即返回 run_id，对应 agent run 在后台执行。
    # 与 _agent_run_handler 一致——handler 不阻塞等待整轮完成，事件经 event.subscribe 推送给客户端。
    async def _session_send_handler(self, params: dict[str, Any]) -> SessionSendMessageResult:
        assert self._sessions is not None
        cmd = SessionSendMessageCommand.model_validate(params)
        self._sessions.ensure_message_available(cmd.session_id)
        run_id = new_run_id()
        run_task = asyncio.create_task(
            self._sessions.send_message(cmd.session_id, cmd.content, run_id=run_id)
        )
        self._running_runs.add(run_task)
        run_task.add_done_callback(self._running_runs.discard)
        return SessionSendMessageResult(run_id=run_id)

    # 返回 session 的完整 Anthropic messages 历史
    async def _session_history_handler(self, params: dict[str, Any]) -> SessionGetHistoryResult:
        assert self._sessions is not None
        cmd = SessionGetHistoryCommand.model_validate(params)
        messages = await self._sessions.get_history(cmd.session_id)
        return SessionGetHistoryResult(messages=messages)

    # 接收客户端权限审批响应，resolve 对应挂起的 Future
    async def _permission_respond_handler(self, params: dict[str, Any]) -> PermissionRespondResult:
        cmd = PermissionRespondCommand.model_validate(params)
        logger.info(
            "permission.respond received tool_use_id=%s decision=%s",
            cmd.tool_use_id, cmd.decision,
        )
        if self._permission_manager is None:
            logger.error("permission.respond: PermissionManager not initialized")
            return PermissionRespondResult(
                ok=False,
                status="unknown",
                message="permission manager is not initialized",
            )
        ack = self._permission_manager.respond(cmd.tool_use_id, cmd.decision)
        return PermissionRespondResult(
            ok=ack.ok,
            status=ack.status,
            message=ack.message,
            decision=ack.decision,
        )

    # 读取 session 权限模式，供 TUI attach、重连和切换会话时同步显示
    async def _permission_mode_get_handler(
        self, params: dict[str, Any]
    ) -> PermissionModeGetResult:
        """返回指定 session 当前仍驻留在 Core 内存中的模式。"""
        assert self._permission_manager is not None
        cmd = PermissionModeGetCommand.model_validate(params)
        return PermissionModeGetResult(
            session_id=cmd.session_id,
            mode=self._permission_manager.get_mode(cmd.session_id),
        )

    # 设置 session 权限模式，独立于 session 消息和运行锁，允许 pending/busy 时切换
    async def _permission_mode_set_handler(
        self, params: dict[str, Any]
    ) -> PermissionModeSetResult:
        """只修改后续工具调用的模式，不批准或取消已有 pending 请求。"""
        assert self._permission_manager is not None
        cmd = PermissionModeSetCommand.model_validate(params)
        mode = self._permission_manager.set_mode(cmd.session_id, cmd.mode)
        return PermissionModeSetResult(session_id=cmd.session_id, mode=mode)

    # 返回当前 session 的审批 pending 快照，供 TUI 首次连接和断线重连恢复同一控件
    async def _permission_pending_handler(
        self, params: dict[str, Any]
    ) -> PermissionPendingResult:
        assert self._permission_manager is not None
        pending_params = dict(params)
        pending_params["type"] = "permission.pending"
        cmd = PermissionPendingCommand.model_validate(pending_params)
        return PermissionPendingResult(
            pending=[
                PendingPermission.model_validate(item)
                for item in self._permission_manager.pending_requests(cmd.session_id)
            ]
        )

    # 将 Core 重启后收到的审批终态交给 SessionManager 恢复原 run
    async def _resume_pending_permission(self, request: dict[str, Any]) -> None:
        """按持久化 checkpoint 继续原 tool_use；失败只记录日志并保留审计状态。"""
        if self._sessions is None:
            logger.error("permission recovery unavailable: session manager is not ready")
            return
        try:
            await self._sessions.resume_pending_permission(request)
        except Exception:
            logger.exception(
                "permission recovery failed tool_use_id=%s",
                request.get("tool_use_id", ""),
            )

    # 手动压缩 session thread，将摘要持久化写入 thread.jsonl
    async def _session_compact_handler(self, params: dict[str, Any]) -> SessionCompactResult:
        assert self._sessions is not None
        cmd = SessionCompactCommand.model_validate(params)
        result = await self._sessions.compact(cmd.session_id, cmd.focus)
        return result  # type: ignore[no-any-return]

    # 关闭 session 并返回 closed 状态
    async def _session_close_handler(self, params: dict[str, Any]) -> SessionCloseResult:
        assert self._sessions is not None
        cmd = SessionCloseCommand.model_validate(params)
        deleted = await self._sessions.close(cmd.session_id)
        # 只有空 session 被真正从磁盘删除时才丢弃内存模式；普通 close 仍可 resume。
        if deleted and self._permission_manager is not None:
            self._permission_manager.clear_mode(cmd.session_id)
            self._permission_manager.clear_interaction(cmd.session_id)
        return SessionCloseResult(status="closed")

    # 读取生效配置摘要（D4.1）：前端用以推断真实可用模型，绝不回传密钥明文
    async def _config_get_handler(self, params: dict[str, Any]) -> ConfigGetResult:
        ConfigGetCommand.model_validate(params)
        cfg = self._config or get_config()
        provider = _infer_provider(cfg.llm.default_model)
        return ConfigGetResult(
            default_model=cfg.llm.default_model,
            provider=provider,
            api_key_present=_api_key_present(provider),
            host=cfg.host,
            port=cfg.port,
        )

    # 注册客户端事件订阅，可选先回放 events.jsonl 历史再接收实时流
    async def _subscribe_handler(self, params: dict[str, Any]) -> EventSubscribeResult:
        cmd = EventSubscribeCommand.model_validate(params)
        writer = get_connection_writer()

        replayed_count = 0
        if cmd.replay_from_run is not None:
            replayed_count = await self._replay_events(
                cmd.replay_from_run, writer, cmd.topics
            )

        assert self._broadcaster is not None
        sub_id = self._broadcaster.subscribe(writer, cmd.topics, cmd.scope)
        return EventSubscribeResult(subscription_id=sub_id, replayed_count=replayed_count)

    # 从 events.jsonl 向 writer 回放匹配 topic 的历史事件，返回已回放条数
    async def _replay_events(
        self,
        run_id: str,
        writer: asyncio.StreamWriter,
        topics: list[str],
    ) -> int:
        # daemon 内 run 事件实际落在 sessions_root/<sid>/runs/<run_id>/events.jsonl；
        # 相对路径 runs/<id> 只在 evals 独立进程的 cwd 出现，daemon 内永远不命中
        assert self._sessions_root is not None
        path: Path | None = None
        for candidate in self._sessions_root.glob(f"*/runs/{run_id}/events.jsonl"):
            path = candidate
            break
        if path is None:
            return 0

        count = 0
        for line in path.read_text().splitlines():
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            event_type: str = event.get("type", "")
            if not any(fnmatch.fnmatch(event_type, p) for p in topics):
                continue
            envelope = EventPushEnvelope(event=event)
            writer.write(envelope.model_dump_json().encode() + b"\n")
            count += 1

        if count:
            await writer.drain()
        return count

    # 启动守护进程：加载配置、初始化日志、启动 TCP 服务器，并等待退出信号
    async def run(self) -> None:
        self._start_time = time.monotonic()
        self._config = get_config()
        setup_logging(self._config)

        sessions_root = _ensure_sessions_dir(Path(self._config.sessions_dir).expanduser())
        self._sessions_root = sessions_root
        logger.info("sessions root: %s", sessions_root)
        self._permission_manager = PermissionManager(
            timeout_s=self._config.permission.timeout_s,
        )
        logger.info(
            "permission manager: default_mode=%s timeout_s=%.1f",
            PermissionMode.ASK.value,
            self._config.permission.timeout_s,
        )
        if self._config.permission.mode != PermissionMode.ASK:
            logger.warning(
                "permission.mode config is ignored; use permission.mode.set or TUI /mode full"
            )

        # 事件流外化（S2 核心装配）：把进程内 EventBus 接到 IPC 广播器，
        # 让 CLI/TUI 等客户端能通过 event.subscribe 订阅到同一份实时事件流
        self._broadcaster = IpcEventBroadcaster()
        self._bus.subscribe(self._broadcaster.handle)
        # 活动状态层（旁路）：把原始 tool/step 事件翻译为稳定的 agent.activity 事件。
        # 只订阅、只追加事件，不改变既有事件协议与 Agent 执行逻辑；未挂载时（如 KamaEval
        # 直接使用 AgentRunner 自带 bus）行为与改造前完全一致。
        ActivityTranslator(self._bus).subscribe()
        # 行为观测层（旁路）：只读订阅原始事件，识别重复失败/失败恢复/提前结束等行为模式，
        # 以 agent.observer 事件追加诊断。同样不改变既有事件协议与 Agent 执行逻辑；
        # 未挂载时（如 KamaEval 直接使用 AgentRunner 自带 bus）行为与改造前完全一致。
        observer = Observer(self._bus)
        observer.subscribe()
        store = SessionStore(sessions_root)
        self._store = store
        # 刻意不在启动时清理空会话目录：daemon 启动路径不得包含删除文件这类副作用。
        # 实测在某些带删除守卫的环境（沙箱 / 安全软件 / 终端管控）下，rmtree 会被进程级拦截，
        # 直接把 daemon 拖死在启动阶段。空会话不进历史由 SessionStore.list_sessions 的内容判定
        # 保证（纯读取、零风险），磁盘残留则由 `kama sessions prune` 显式清理。
        assert self._config is not None
        compact_provider = make_provider(self._config.llm.default_model)

        self._mcp_manager = McpServerManager()
        if self._config.mcp.servers:
            logger.info("mcp: starting %d server(s)", len(self._config.mcp.servers))
            await self._mcp_manager.start_all(self._config.mcp.servers)

        assert self._permission_manager is not None
        terminal_reconciler = AgentRunner(self._config, bus=self._bus)
        reconciled_terminals = await terminal_reconciler.reconcile_terminal_runs(
            sessions_root
        )
        if reconciled_terminals:
            logger.info(
                "run-state recovery: reconciled %d completed terminal run(s)",
                reconciled_terminals,
            )
        restored_permissions = self._permission_manager.restore_run_states(sessions_root)
        if restored_permissions:
            logger.info(
                "run-state recovery: restored %d tool execution state(s)",
                restored_permissions,
            )
        self._sessions = SessionManager(
            store,
            runner_factory=lambda: AgentRunner(
                self._config,  # type: ignore[arg-type]
                bus=self._bus,
                permission_manager=self._permission_manager,
                mcp_manager=self._mcp_manager,
                observer=observer,
            ),
            bus=self._bus,
            provider=compact_provider,
            pending_permission_checker=self._permission_manager.has_pending_for_session,
        )
        self._permission_manager.set_resume_callback(self._resume_pending_permission)
        recovered_grants = self._permission_manager.resume_approved_requests()
        if recovered_grants:
            logger.info("permission recovery: resumed %d approved request(s)", recovered_grants)

        server = SocketServer(
            self._config.host,
            self._config.port,
            self._broadcaster,
        )
        server.register("core.ping", self._ping_handler)
        server.register("agent.run", self._agent_run_handler)
        server.register("workspace.checkpoints", self._workspace_checkpoints_handler)
        server.register("workspace.rewind", self._workspace_rewind_handler)
        server.register("event.subscribe", self._subscribe_handler)
        server.register("session.create", self._session_create_handler)
        server.register("session.list", self._session_list_handler)
        server.register("session.resume", self._session_resume_handler)
        server.register("session.send_message", self._session_send_handler)
        server.register("session.get_history", self._session_history_handler)
        server.register("session.close", self._session_close_handler)
        server.register("permission.respond", self._permission_respond_handler)
        server.register("permission.mode.get", self._permission_mode_get_handler)
        server.register("permission.mode.set", self._permission_mode_set_handler)
        server.register("permission.pending", self._permission_pending_handler)
        server.register("permission.list", self._permission_pending_handler)
        server.register("session.compact", self._session_compact_handler)
        server.register("config.get", self._config_get_handler)

        addr = await server.start()
        logger.info("kama-core %s listening addr=%s", kama_claude.__version__, addr)
        logger.info("config: %s", self._config)

        loop = asyncio.get_running_loop()
        shutdown = asyncio.Event()
        # Windows 没有 POSIX 信号模型，add_signal_handler 会抛 NotImplementedError，
        # 因此只在非 Windows 平台（Linux/macOS）注册 SIGINT/SIGTERM 实现优雅退出
        if sys.platform != "win32":
            loop.add_signal_handler(signal.SIGINT, shutdown.set)
            loop.add_signal_handler(signal.SIGTERM, shutdown.set)

        await shutdown.wait()

        logger.info("shutting down")
        if self._permission_manager is not None:
            # 先保留 pending 审批快照，再取消协程；重启后可由 permission.respond 接管。
            self._permission_manager.suspend_all()
        for run_task in list(self._running_runs):
            run_task.cancel()
        if self._running_runs:
            await asyncio.gather(*self._running_runs, return_exceptions=True)
        if self._mcp_manager is not None:
            await self._mcp_manager.stop_all()
        await server.stop()


# 清理无效的 SSL_CERT_FILE：httpx 会强制读取 os.environ["SSL_CERT_FILE"] 加载 CA 证书，
# 若该变量指向的文件不存在，daemon 初始化 anthropic 客户端时会直接 FileNotFoundError 崩溃。
# 这里仅在"变量存在但文件不存在"时移除它，让它回退到 certifi 内置证书，避免启动即崩。
def _sanitize_ssl_cert_env() -> None:
    path = os.environ.get("SSL_CERT_FILE")
    if path and not os.path.isfile(path):
        os.environ.pop("SSL_CERT_FILE", None)


# 同步入口：启动 CoreApp 事件循环
def run() -> None:
    # kama-core 是 daemon 本体入口，不解析子命令。历史上带参数调用（如
    # `kama-core stop`）时参数被静默忽略、然后照常尝试启动 —— 端口被占时只打
    # "core already running"，用户会当成 "stop 失效"。这里显式拒绝并指路。
    extra = sys.argv[1:]
    if extra:
        print(
            f"kama-core 不接受参数 {extra!r}：它是 daemon 本体入口，不是生命周期命令。\n"
            "请使用 kama CLI 的子命令：kama core start | stop | status",
            file=sys.stderr,
        )
        raise SystemExit(2)
    _sanitize_ssl_cert_env()
    asyncio.run(CoreApp().run())


# 允许 `python -m kama_claude.core.app` 直接拉起 daemon。
# 桌面端（desktop/src/main/index.ts 与 daemonManager.ts）默认以
# `-m kama_claude.core.app` 方式 spawn 子进程；缺此守卫时该命令只会静默 import
# 后退出（rc=0、无任何输出），导致桌面端"自动启动 daemon"永远失败。
# 另两条入口不受影响：`kama-core` console script 走 app:run；
# `python -m kama_claude.core` 走 core/__main__.py——两者下本模块 __name__
# 均非 "__main__"，守卫不会触发，故不会重复启动。
if __name__ == "__main__":
    run()
