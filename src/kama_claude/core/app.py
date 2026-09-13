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
from datetime import UTC
from pathlib import Path
from typing import Any

from pydantic import BaseModel

import kama_claude
from kama_claude.core.bus.commands import (
    AgentResumeCommand,
    AgentResumeResult,
    AgentRunCommand,
    AgentRunResult,
    CheckpointEntry,
    ConfigGetCommand,
    ConfigGetResult,
    EventSubscribeCommand,
    EventSubscribeResult,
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
from kama_claude.core.bus.envelope import EventPushEnvelope
from kama_claude.core.checkpoints import list_checkpoints, rewind_to_checkpoint
from kama_claude.core.config import KamaConfig, get_config
from kama_claude.core.events.activity import ActivityTranslator
from kama_claude.core.events.bus import EventBus
from kama_claude.core.events.observer import Observer
from kama_claude.core.llm import make_provider
from kama_claude.core.logging_setup import setup_logging
from kama_claude.core.mcp.server import McpServerManager
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.permissions.storage import load_policy_file
from kama_claude.core.resume import build_resume_goal, scan_and_mark_interrupted_runs
from kama_claude.core.runner import AgentRunner
from kama_claude.core.runs import new_run_id
from kama_claude.core.session import SessionManager, SessionStore
from kama_claude.core.tools.workspace import resolve_workspace
from kama_claude.core.trace.record import TraceRecord
from kama_claude.core.trace.writer import TraceWriter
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


def _now() -> str:
    return datetime.datetime.now(UTC).isoformat()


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
        self._trace: TraceWriter | None = None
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

    # 将 EventBus 事件写入 trace（作为 EventBus 订阅者）
    async def _trace_event_handler(self, event: BaseModel) -> None:
        assert self._trace is not None
        event_dict = event.model_dump()
        self._trace.emit(
            TraceRecord(
                ts=_now(),
                direction="CORE",
                layer="event",
                kind="event",
                run_id=event_dict.get("run_id"),
                data=event_dict,
            )
        )

    # 启动一次 agent run：异步创建 AgentRunner 并立即返回 run_id
    async def _agent_run_handler(self, params: dict[str, Any]) -> AgentRunResult:
        assert self._sessions is not None
        cmd = AgentRunCommand.model_validate(params)
        session = await self._sessions.create(mode="one_shot", title=cmd.goal[:40])
        run_id = new_run_id()
        run_task = asyncio.create_task(
            self._sessions.send_message(session.id, cmd.goal, run_id=run_id)
        )
        self._running_runs.add(run_task)
        run_task.add_done_callback(self._running_runs.discard)
        return AgentRunResult(run_id=run_id)

    # 一键续跑（Context Reset）：以 harness 生成的交接文档开新 run，不回放全量旧消息；
    # 无可续跑 run 时 resumed=false 返回，由客户端决定提示
    async def _agent_resume_handler(self, params: dict[str, Any]) -> AgentResumeResult:
        assert self._sessions is not None and self._store is not None
        cmd = AgentResumeCommand.model_validate(params)
        session = self._store.read_meta(cmd.session_id)
        goal = build_resume_goal(self._store, cmd.session_id)
        if goal is None:
            logger.info("agent.resume: nothing to resume session_id=%s", cmd.session_id)
            return AgentResumeResult(resumed=False)
        # 新会话承接续跑：Context Reset 从磁盘状态重读，旧 session 原样保留在历史里
        new_session = await self._sessions.create(
            mode=cmd.mode,
            title=f"resume: {session.title}"[:60],
            workspace_path=session.workspace_path,
        )
        run_id = new_run_id()
        run_task = asyncio.create_task(
            self._sessions.send_message(new_session.id, goal, run_id=run_id)
        )
        self._running_runs.add(run_task)
        run_task.add_done_callback(self._running_runs.discard)
        logger.info(
            "agent.resume: started run_id=%s old_session=%s new_session=%s",
            run_id, cmd.session_id, new_session.id,
        )
        return AgentResumeResult(resumed=True, run_id=run_id, new_session_id=new_session.id)

    # 解析会话绑定的 workspace；无绑定或会话不可见时返回 None（daemon cwd 语义）
    def _session_workspace(self, session_id: str) -> Path | None:
        assert self._sessions is not None
        return resolve_workspace(self._sessions.workspace_path(session_id))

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
            return PermissionRespondResult()
        self._permission_manager.respond(cmd.tool_use_id, cmd.decision)
        return PermissionRespondResult()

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
        await self._sessions.close(cmd.session_id)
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

    # 启动守护进程：加载配置、初始化日志、启动 trace、启动 TCP 服务器，并等待退出信号
    async def run(self) -> None:
        self._start_time = time.monotonic()
        self._config = get_config()
        setup_logging(self._config)

        if self._config.trace.enabled:
            trace_path = Path(self._config.trace.file).expanduser()
            self._trace = TraceWriter(trace_path)
            await self._trace.start()
            self._bus.subscribe(self._trace_event_handler)

        policy_file = Path("~/.kama/policy.toml").expanduser()
        # D1 sandbox：启动期硬校验沙箱载体——不可用直接退出，绝不静默降级为非沙箱
        if self._config.permission.mode == "sandbox":
            from kama_claude.core.tools.sandbox import SandboxSpec, ensure_sandbox_available

            try:
                ensure_sandbox_available(SandboxSpec(
                    carrier=self._config.permission.sandbox_carrier,
                    wsl_distro=self._config.permission.sandbox_wsl_distro,
                    docker_image=self._config.permission.sandbox_docker_image,
                ))
            except RuntimeError as exc:
                raise SystemExit(str(exc)) from exc
        self._permission_manager = PermissionManager(
            policy_file=policy_file,
            timeout_s=self._config.permission.timeout_s,
            mode=self._config.permission.mode,
        )
        logger.info(
            "permission manager: mode=%s timeout_s=%.1f  persistent=%d entries",
            self._config.permission.mode,
            self._config.permission.timeout_s,
            len(load_policy_file(policy_file)),
        )

        # 事件流外化（S2 核心装配）：把进程内 EventBus 接到 IPC 广播器，
        # 让 CLI/TUI 等客户端能通过 event.subscribe 订阅到同一份实时事件流
        self._broadcaster = IpcEventBroadcaster(trace=self._trace)
        self._bus.subscribe(self._broadcaster.handle)
        # 活动状态层（旁路）：把原始 tool/step 事件翻译为稳定的 agent.activity 事件。
        # 只订阅、只追加事件，不改变既有事件协议与 Agent 执行逻辑；未挂载时（如 KamaEval
        # 直接使用 AgentRunner 自带 bus）行为与改造前完全一致。
        ActivityTranslator(self._bus).subscribe()
        # 行为观测层（旁路）：只读订阅原始事件，识别重复失败/失败恢复/提前结束等行为模式，
        # 以 agent.observer 事件追加诊断。同样不改变既有事件协议与 Agent 执行逻辑；
        # 未挂载时（如 KamaEval 直接使用 AgentRunner 自带 bus）行为与改造前完全一致。
        Observer(self._bus).subscribe()
        sessions_root = _ensure_sessions_dir(Path(self._config.sessions_dir).expanduser())
        self._sessions_root = sessions_root
        logger.info("sessions root: %s", sessions_root)
        store = SessionStore(sessions_root)
        self._store = store
        # 崩溃恢复标记（D2）：启动时给上次 daemon 生命周期残留的"无 run.finished"事件流
        # 补记 reason=interrupted（对账可查）；只标记不自动续跑，是否恢复由人决定
        marked = scan_and_mark_interrupted_runs(sessions_root)
        if marked:
            logger.info("startup scan: marked %d interrupted run(s): %s", len(marked), marked)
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

        self._sessions = SessionManager(
            store,
            runner_factory=lambda: AgentRunner(
                self._config,  # type: ignore[arg-type]
                bus=self._bus,
                trace=self._trace,
                permission_manager=self._permission_manager,
                mcp_manager=self._mcp_manager,
            ),
            bus=self._bus,
            provider=compact_provider,
        )

        server = SocketServer(
            self._config.host,
            self._config.port,
            self._broadcaster,
            trace=self._trace,
        )
        server.register("core.ping", self._ping_handler)
        server.register("agent.run", self._agent_run_handler)
        server.register("agent.resume", self._agent_resume_handler)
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
        for run_task in list(self._running_runs):
            run_task.cancel()
        if self._running_runs:
            await asyncio.gather(*self._running_runs, return_exceptions=True)
        if self._mcp_manager is not None:
            await self._mcp_manager.stop_all()
        await server.stop()
        if self._trace is not None:
            await self._trace.stop()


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
