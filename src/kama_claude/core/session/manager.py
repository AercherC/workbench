"""
会话生命周期管理器。

职责：协调聊天会话的创建、恢复、消息执行、压缩和关闭。
架构位置：位于会话领域层，上接 IPC 会话命令，下接 AgentRunner 与本地会话存储。
主要流程：维护活动会话与锁，调用 AgentRunner 处理消息，并让 SessionStore 持久化可恢复上下文。
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from kama_claude.core.bus.envelope import HandlerError
from kama_claude.core.bus.events import (
    SessionClosedEvent,
    SessionCreatedEvent,
    SessionMessageReceivedEvent,
    SessionResumedEvent,
    SessionWaitingForInputEvent,
    SkillInvokedEvent,
)
from kama_claude.core.events.bus import EventBus
from kama_claude.core.runs import new_run_id
from kama_claude.core.session.model import Session, SessionMode
from kama_claude.core.session.store import SessionStore
from kama_claude.core.skills.loader import SkillLoader
from kama_claude.core.tools.workspace import WorkspaceBindingError, require_workspace

if TYPE_CHECKING:
    from kama_claude.core.llm.base import LLMProvider
    from kama_claude.core.runner import AgentRunner

SESSION_NOT_FOUND = -32010
SESSION_CLOSED = -32011
SESSION_BUSY = -32012
WORKSPACE_BINDING_ERROR = -32013


# 返回当前 UTC 时间的 ISO 8601 字符串
def _now() -> str:
    return datetime.now(UTC).isoformat()


class SessionManager:
    # 初始化会话管理器，接入文件存储、runner 工厂、事件总线和可选的 LLM provider（用于手动压缩）
    """管理聊天会话的内存状态、并发锁和持久化生命周期。"""

    def __init__(
        self,
        store: SessionStore,
        runner_factory: Callable[[], AgentRunner],
        bus: EventBus,
        provider: LLMProvider | None = None,
        pending_permission_checker: Callable[[str], bool] | None = None,
    ) -> None:
        self._store = store
        self._runner_factory = runner_factory
        self._bus = bus
        self._provider = provider
        self._sessions: dict[str, Session] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._skill_loader = SkillLoader()
        self._pending_permission_checker = pending_permission_checker

    # 创建内存 session；首次收到消息后才写盘，避免空白会话出现在历史记录中。
    # workspace_path 可选，绑定到该会话（属于 Session，不修改 daemon 全局 cwd）。
    async def create(
        self, mode: SessionMode, title: str = "", workspace_path: str | None = None
    ) -> Session:
        # 创建 session 前固定并校验显式 workspace，避免失效路径稍后静默回到 daemon cwd
        try:
            resolved_workspace = require_workspace(workspace_path)
        except WorkspaceBindingError as exc:
            raise HandlerError(
                WORKSPACE_BINDING_ERROR,
                f"workspace_binding_error: {exc}",
            ) from exc
        sid = f"sess-{uuid.uuid4().hex[:12]}"
        ts = _now()
        session = Session(
            id=sid,
            mode=mode,
            status="active",
            title=title,
            created_at=ts,
            updated_at=ts,
            run_ids=[],
            workspace_path=(
                str(resolved_workspace) if resolved_workspace is not None else None
            ),
        )
        self._sessions[sid] = session
        self._locks[sid] = asyncio.Lock()
        await self._bus.publish(SessionCreatedEvent(session_id=sid, mode=mode, ts=ts))
        return session

    # 返回磁盘中可恢复的聊天会话，供 TUI 构建历史选择列表。
    def list_sessions(self) -> list[Session]:
        return [session for session in self._store.list_sessions() if session.mode == "chat"]

    # 将磁盘会话重新装入内存并恢复为 active，使后续消息沿用原 thread 上下文。
    async def resume(self, sid: str) -> Session:
        session = self._sessions.get(sid)
        if session is None:
            try:
                session = self._store.read_meta(sid)
            except (OSError, KeyError, TypeError, ValueError):
                raise HandlerError(SESSION_NOT_FOUND, "session not found") from None
            if session.mode != "chat":
                raise HandlerError(SESSION_NOT_FOUND, "chat session not found")
            self._sessions[sid] = session
            self._locks[sid] = asyncio.Lock()

        # 每次恢复都重新确认目录仍然存在，防止已删除 workspace 被静默替换为 daemon cwd
        try:
            resolved_workspace = require_workspace(session.workspace_path)
        except WorkspaceBindingError as exc:
            raise HandlerError(
                WORKSPACE_BINDING_ERROR,
                f"workspace_binding_error: {exc}",
            ) from exc
        session.workspace_path = (
            str(resolved_workspace) if resolved_workspace is not None else None
        )

        session.status = "active"
        session.updated_at = _now()
        # 从未产生过消息的空会话不落盘，保持"空会话不进历史目录"的约定。
        # 这条路径真实可达：TUI 新建会话后若断线重连，会用 session.resume 回到同一会话，
        # 若无条件写盘就会把用户从未使用过的会话留在磁盘上。
        if session.run_ids or self._store.has_conversation(sid) is not False:
            self._store.write_meta(session)
        await self._bus.publish(SessionResumedEvent(session_id=sid, ts=session.updated_at))
        return session

    # 处理用户消息，追加 thread 并启动一次 agent run
    async def send_message(self, sid: str, content: str, *, run_id: str | None = None) -> str:
        session = self._get_session(sid)
        lock = self._locks[sid]
        self.ensure_message_available(sid)

        async with lock:
            if session.status == "closed":
                raise HandlerError(SESSION_CLOSED, "session already closed")
            if self._has_pending_permission(sid):
                raise HandlerError(SESSION_BUSY, "session has a pending permission request")
            # run 前再次校验目录仍在，避免先写入消息后才发现 workspace 已失效
            try:
                resolved_workspace = require_workspace(session.workspace_path)
            except WorkspaceBindingError as exc:
                raise HandlerError(
                    WORKSPACE_BINDING_ERROR,
                    f"workspace_binding_error: {exc}",
                ) from exc
            session.workspace_path = (
                str(resolved_workspace) if resolved_workspace is not None else None
            )

            if session.status == "waiting_for_input":
                await self._bus.publish(SessionResumedEvent(session_id=sid, ts=_now()))

            self._store.append_message(sid, "user", content)
            await self._bus.publish(
                SessionMessageReceivedEvent(session_id=sid, content=content, ts=_now())
            )

            if not session.title:
                session.title = content[:40]

            run_id = run_id or new_run_id()
            session.run_ids.append(run_id)
            session.updated_at = _now()
            self._store.write_meta(session)

            # Skill 解析：检测 "/" 前缀，展开为系统提示覆盖和工具白名单
            goal = content
            system_prompt_override: str | None = None
            tool_whitelist: list[str] | None = None
            if content.startswith("/"):
                parts = content[1:].split(None, 1)
                skill_name = parts[0]
                arguments = parts[1] if len(parts) > 1 else ""
                skill = self._skill_loader.resolve(skill_name)
                if skill is not None:
                    goal = self._skill_loader.render_prompt(skill, arguments)
                    system_prompt_override = skill.system_prompt_template
                    tool_whitelist = skill.allowed_tools or None
                    await self._bus.publish(
                        SkillInvokedEvent(
                            skill_name=skill_name,
                            arguments=arguments,
                            run_id=run_id,
                            ts=_now(),
                        )
                    )

            runner = self._runner_factory()
            await runner.run_and_capture(
                goal,
                run_id=run_id,
                session=session,
                store=self._store,
                system_prompt_override=system_prompt_override,
                tool_whitelist=tool_whitelist,
            )

            session.updated_at = _now()
            if session.mode == "one_shot":
                session.status = "closed"
                await self._bus.publish(SessionClosedEvent(session_id=sid, ts=session.updated_at))
            else:
                session.status = "waiting_for_input"
                await self._bus.publish(
                    SessionWaitingForInputEvent(
                        session_id=sid,
                        last_run_id=run_id,
                        ts=session.updated_at,
                    )
                )
            self._store.write_meta(session)
            return run_id

    # 在 IPC 创建后台 run 前同步检查 session 是否能接收新消息
    def ensure_message_available(self, sid: str) -> None:
        """及时拒绝锁定或等待权限恢复的 session，避免先返回无效 run_id。"""
        session = self._get_session(sid)
        # IPC 返回 run_id 前确认显式 workspace 仍有效，避免客户端拿到不会启动的 run
        try:
            require_workspace(session.workspace_path)
        except WorkspaceBindingError as exc:
            raise HandlerError(
                WORKSPACE_BINDING_ERROR,
                f"workspace_binding_error: {exc}",
            ) from exc
        if session.status == "closed":
            raise HandlerError(SESSION_CLOSED, "session already closed")
        if self._locks[sid].locked():
            raise HandlerError(SESSION_BUSY, "session busy")
        if self._has_pending_permission(sid):
            raise HandlerError(SESSION_BUSY, "session has a pending permission request")

    # 查询待审批状态；没有接入权限管理器的独立测试/调用方保持原有行为
    def _has_pending_permission(self, sid: str) -> bool:
        """调用 Core 注入的权限快照检查器判断 session 是否处于恢复交接。"""
        return (
            self._pending_permission_checker is not None
            and self._pending_permission_checker(sid)
        )

    # Core 重启后接管已获批的 pending tool_use，不追加用户消息也不重新请求模型
    async def resume_pending_permission(self, request: dict[str, Any]) -> None:
        """加载原 session/run checkpoint，执行一次原工具并恢复后续 loop。"""
        sid = str(request.get("session_id", ""))
        session = self._sessions.get(sid)
        if session is None:
            try:
                session = self._store.read_meta(sid)
            except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
                raise HandlerError(SESSION_NOT_FOUND, "session not found") from None
            self._sessions[sid] = session
            self._locks[sid] = asyncio.Lock()
        lock = self._locks[sid]
        if lock.locked():
            raise HandlerError(SESSION_BUSY, "session busy")
        async with lock:
            runner = self._runner_factory()
            await runner.resume_pending_permission(request, session=session, store=self._store)
            session.updated_at = _now()
            if session.mode == "one_shot":
                session.status = "closed"
                await self._bus.publish(SessionClosedEvent(session_id=sid, ts=session.updated_at))
            else:
                session.status = "waiting_for_input"
                await self._bus.publish(
                    SessionWaitingForInputEvent(
                        session_id=sid,
                        last_run_id=str(request.get("run_id", "")),
                        ts=session.updated_at,
                    )
                )
            self._store.write_meta(session)

    # 关闭指定 session；从未产生消息的空会话直接删除，不进入历史记录。
    async def close(self, sid: str) -> bool:
        """关闭 session，并返回是否执行了永久删除。"""
        session = self._get_session(sid)
        lock = self._locks[sid]
        if lock.locked():
            raise HandlerError(SESSION_BUSY, "session busy")
        async with lock:
            session.status = "closed"
            session.updated_at = _now()
            deleted = not (session.run_ids or self._store.has_conversation(sid))
            if not deleted:
                self._store.write_meta(session)
            else:
                self._store.delete_session(sid)
            await self._bus.publish(SessionClosedEvent(session_id=sid, ts=session.updated_at))
            return deleted

    # 手动压缩指定 session 的 thread，将摘要持久化写入 thread.jsonl
    async def compact(self, sid: str, focus: str = "") -> Any:
        self._get_session(sid)
        lock = self._locks[sid]
        if lock.locked():
            raise HandlerError(SESSION_BUSY, "session busy")
        if self._provider is None:
            raise HandlerError(-32020, "provider not available for compaction")
        async with lock:
            from kama_claude.core.bus.commands import SessionCompactResult
            from kama_claude.core.compact.compactor import Compactor
            messages = self._store.read_messages(sid)
            session_dir = self._store.session_dir(sid)
            compactor = Compactor(self._bus, session_dir, sid)
            result = await compactor.compact_messages(messages, self._provider, focus=focus)
            if result is None:
                raise HandlerError(-32021, "compaction failed or not beneficial")
            self._store.write_compacted(sid, [
                {"role": "user", "content": result.summary_text},
                {"role": "assistant", "content": "Understood, I'll continue from this summary."},
            ])
            return SessionCompactResult(
                summary_tokens=result.summary_tokens,
                saved_tokens=max(0, result.original_token_estimate - result.summary_tokens),
            )

    # 读取指定 session 的完整 thread 历史
    async def get_history(self, sid: str) -> list[dict[str, Any]]:
        self._get_session(sid)
        return self._store.read_messages(sid)

    # 从内存索引取 session，不存在时抛 JSON-RPC 结构化错误
    def _get_session(self, sid: str) -> Session:
        session = self._sessions.get(sid)
        if session is None:
            raise HandlerError(SESSION_NOT_FOUND, "session not found")
        return session

    # 查询会话绑定的 workspace：先内存（create 未落盘 meta 前的窗口期可见），
    # 再磁盘 meta（本进程未接触过的历史会话）；两处都无则 None
    def workspace_path(self, sid: str) -> str | None:
        session = self._sessions.get(sid)
        if session is not None:
            return session.workspace_path
        try:
            return self._store.read_meta(sid).workspace_path
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            return None
