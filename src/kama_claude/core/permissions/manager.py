"""
权限审批协调器。

职责：连接权限策略、用户询问事件和审批结果，是危险工具执行前的控制点。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：先计算策略决定；需要询问时创建可持久化等待项并发布事件，收到响应后只完成原调用。
"""

from __future__ import annotations

import asyncio
import datetime
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC
from pathlib import Path
from typing import Any

from kama_claude.core.permissions.policy import (
    DEFAULT_POLICIES,
    PermissionDecision,
    PermissionInteraction,
    PermissionMode,
    PolicyEvaluation,
    ToolPolicy,
    evaluate_with_reason,
    normalize_permission_mode,
    param_preview,
)
from kama_claude.core.permissions.policy import evaluate as evaluate_policy
from kama_claude.core.run_state import (
    ExecutionPhase,
    load_recoverable_run_states,
    read_execution_phase,
    read_run_checkpoint,
    write_execution_phase,
)
from kama_claude.core.test_faults import crash_if

logger = logging.getLogger(__name__)

_VALID_RESPONSES = frozenset({"allow_once", "deny_once"})
# 生成统一的 UTC 时间戳
def _now() -> str:
    return datetime.datetime.now(UTC).isoformat()


@dataclass
class PendingPermission:
    """描述一个进程内等待项及其 IPC 快照。"""

    tool_use_id: str
    run_id: str
    session_id: str
    tool_name: str
    params: dict[str, Any]
    param_preview: str
    created_at: str
    expires_at: str | None = None
    status: str = "pending"
    decision: str = ""
    reason: str = ""
    checkpoint_path: str = ""
    # 仅进程内标记：该记录来自磁盘恢复，用于区分 granted 事件的来源，不改变审批决定。
    recovered: bool = field(default=False, repr=False, compare=False)
    future: asyncio.Future[str] | None = field(default=None, repr=False, compare=False)

    # 将待审批记录转换为不含 Future 的 IPC 快照
    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_use_id": self.tool_use_id,
            "run_id": self.run_id,
            "session_id": self.session_id,
            "tool_name": self.tool_name,
            "params": dict(self.params),
            "param_preview": self.param_preview,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "status": self.status,
            "decision": self.decision,
            "reason": self.reason,
            "checkpoint_path": self.checkpoint_path,
        }

@dataclass(frozen=True)
class PermissionAck:
    """permission.respond 的明确确认结果，供 TUI 判断是否可以收起控件。"""

    ok: bool
    status: str
    message: str
    decision: str = ""


# 管理工具调用权限：策略评估、可恢复审批挂起、缓存和终态区分
class PermissionManager:
    """协调工具策略判断、会话模式、交互式询问和审批状态交接。"""

    # 初始化权限策略和进程内等待项；跨进程状态由 run_state 启动扫描恢复
    def __init__(
        self,
        policies: dict[str, ToolPolicy] | None = None,
        *,
        timeout_s: float = 0.0,
    ) -> None:
        if timeout_s < 0:
            raise ValueError("permission timeout must be non-negative")
        # 默认模式只存在于 Core 内存，且永远是 ASK；实际 Full Access 必须绑定 session。
        self._default_mode = PermissionMode.ASK
        self._session_modes: dict[str, PermissionMode] = {}
        # 交互方式与权限模式正交；普通 session 默认允许 TUI 等待人工审批。
        self._session_interactions: dict[str, PermissionInteraction] = {}
        self._policies: dict[str, ToolPolicy] = policies or dict(DEFAULT_POLICIES)
        self._pending: dict[str, PendingPermission] = {}
        self._history: dict[str, PendingPermission] = {}
        # 0 表示无限等待；交互式审批默认不因客户端暂时离线而失效
        self._timeout_s = timeout_s
        self._resume_callback: Callable[[dict[str, Any]], Awaitable[None]] | None = None
        self._resume_tasks: set[asyncio.Task[None]] = set()
        self._resume_tool_ids: set[str] = set()
        self._recovery_sessions: dict[str, int] = {}
        # 仅当前 Core 生命周期有效：记录 shutdown 时需要等待审批恢复的 run。
        self._suspended_runs: set[str] = set()

    # 返回 session 当前权限模式；未知或空 session 使用 Core 默认 ASK
    def get_mode(self, session_id: str) -> PermissionMode:
        """读取指定 session 的权限模式，默认值始终是询问模式。"""
        if not session_id:
            return self._default_mode
        return self._session_modes.get(session_id, self._default_mode)

    # 设置 session 权限模式；只影响之后进入权限判断的新工具调用
    def set_mode(self, session_id: str, mode: PermissionMode | str) -> PermissionMode:
        """设置并返回 session 模式，不触碰已经 pending 或已执行的调用。"""
        if not session_id:
            raise ValueError("session_id is required to set permission mode")
        normalized = normalize_permission_mode(mode)
        self._session_modes[session_id] = normalized
        return normalized

    # 清理 session 的显式模式，使其回到当前 Core 默认 ASK
    def clear_mode(self, session_id: str) -> None:
        """移除指定 session 的模式覆盖，供 session 生命周期清理使用。"""
        self._session_modes.pop(session_id, None)

    # 返回 session 当前权限交互方式；未知 session 默认保持交互式兼容行为
    def get_interaction(self, session_id: str) -> PermissionInteraction:
        """读取指定 session 的交互方式，默认值始终是 interactive。"""
        if not session_id:
            return PermissionInteraction.INTERACTIVE
        return self._session_interactions.get(
            session_id, PermissionInteraction.INTERACTIVE
        )

    # 设置 session 权限交互方式；只影响尚未进入 Permission pending 的调用
    def set_interaction(
        self, session_id: str, interaction: PermissionInteraction | str
    ) -> PermissionInteraction:
        """设置并返回交互方式，不触碰已经存在的 pending 请求。"""
        if not session_id:
            raise ValueError("session_id is required to set permission interaction")
        try:
            normalized = (
                interaction
                if isinstance(interaction, PermissionInteraction)
                else PermissionInteraction(interaction)
            )
        except ValueError:
            raise ValueError(f"unknown permission interaction: {interaction!r}") from None
        self._session_interactions[session_id] = normalized
        return normalized

    # 清理 session 的显式交互方式，使其回到普通交互式默认值
    def clear_interaction(self, session_id: str) -> None:
        """移除指定 session 的交互方式覆盖，供 session 生命周期清理使用。"""
        self._session_interactions.pop(session_id, None)

    # 注册 Core 重启后审批通过时恢复 run 的异步回调
    def set_resume_callback(
        self, callback: Callable[[dict[str, Any]], Awaitable[None]] | None
    ) -> None:
        """保存负责从 run checkpoint 继续执行的回调。"""
        self._resume_callback = callback

    # 从唯一 run_state 恢复审批等待和已批准的工具交接，不发布重复 requested 事件
    def restore_run_states(self, sessions_root: Path) -> int:
        restored = 0
        for raw in load_recoverable_run_states(sessions_root):
            tool_use_id = str(raw["tool_use_id"])
            if tool_use_id in self._pending or tool_use_id in self._history:
                continue
            phase = ExecutionPhase(str(raw["execution_phase"]))
            request = PendingPermission(
                tool_use_id=tool_use_id,
                run_id=str(raw["run_id"]),
                session_id=str(raw["session_id"]),
                tool_name=str(raw["tool_name"]),
                params=dict(raw.get("params") or {}),
                param_preview=param_preview(
                    str(raw["tool_name"]), dict(raw.get("params") or {})
                ),
                created_at=_now(),
                checkpoint_path=str(raw["checkpoint_path"]),
                recovered=True,
            )
            if phase == ExecutionPhase.WAITING_PERMISSION:
                self._pending[tool_use_id] = request
            else:
                request.status = "granted"
                raw_decision = raw.get("permission_decision")
                request.decision = (
                    str(raw_decision)
                    if raw_decision == "allow_once"
                    else "allow_once"
                )
                request.reason = "explicit" if raw_decision else "auto"
                self._history[tool_use_id] = request
            restored += 1
        return restored

    # Core 启动后接管此前已明确批准但尚未领取执行权的请求
    def resume_approved_requests(self) -> int:
        """调度仍处于工具执行交接阶段的批准请求，返回本次调度数量。"""
        self._expire_due_requests()
        scheduled = 0
        for request in list(self._history.values()):
            if request.status != "granted" or not self._needs_execution_resume(request):
                continue
            if self._schedule_resume(request):
                scheduled += 1
        return scheduled

    # 根据唯一 run_state 判断已批准请求是否仍需要恢复，避免已完成工具再次执行
    @staticmethod
    def _needs_execution_resume(request: PendingPermission) -> bool:
        if not request.checkpoint_path:
            return True
        checkpoint = read_run_checkpoint(Path(request.checkpoint_path))
        if checkpoint is None:
            return True
        phase = read_execution_phase(checkpoint)
        if "execution_phase" not in checkpoint:
            # 兼容四态字段加入前的旧检查点：已批准记录仍按原恢复路径接管。
            return True
        return phase in (
            ExecutionPhase.APPROVED,
            ExecutionPhase.EXECUTING,
            ExecutionPhase.RESULT_SAVED,
        )

    # 对工具名和参数执行静态评估，不创建等待项
    def evaluate(
        self,
        tool_name: str,
        params: dict[str, Any],
        *,
        session_id: str = "",
        workspace: Path | None = None,
        cwd: Path | None = None,
    ) -> PermissionDecision:
        """返回 allow、deny 或 ask；workspace 只用于 bash 的越界判断。"""
        policy = self._policies.get(tool_name)
        return evaluate_policy(
            tool_name,
            params,
            policy,
            workspace=workspace,
            cwd=cwd,
            mode=self.get_mode(session_id),
        )

    # 记录无需创建审批 Future 的终态原因，复用现有 history 供 invocation 查询。
    def _remember_terminal_reason(
        self,
        *,
        tool_use_id: str,
        tool_name: str,
        params: dict[str, Any],
        session_id: str,
        decision: str,
        reason: str,
        run_id: str,
        checkpoint_path: Path | None,
    ) -> None:
        """保存静态拒绝或 unattended 拒绝的权威 policy reason。"""
        self._history[tool_use_id] = PendingPermission(
            tool_use_id=tool_use_id,
            run_id=run_id,
            session_id=session_id,
            tool_name=tool_name,
            params=dict(params),
            param_preview=param_preview(tool_name, params),
            created_at=_now(),
            status="denied",
            decision=decision,
            reason=reason,
            checkpoint_path=str(checkpoint_path) if checkpoint_path is not None else "",
        )

    # 返回当前仍需用户处理的审批记录，可按 session 过滤供 TUI 重连恢复
    def pending_requests(self, session_id: str | None = None) -> list[dict[str, Any]]:
        """返回稳定排序的 pending 请求快照，不暴露 Future 或进程对象。"""
        self._expire_due_requests()
        values = [
            request
            for request in self._pending.values()
            if request.status == "pending"
            and (session_id is None or not session_id or request.session_id == session_id)
        ]
        values.sort(key=lambda item: (item.created_at, item.tool_use_id))
        return [request.to_dict() for request in values]

    # 判断 session 是否仍有待用户处理的审批，供会话入口恢复后维持 busy 语义
    def has_pending_for_session(self, session_id: str) -> bool:
        """返回指定 session 是否仍在等待审批或执行已获批的恢复任务。"""
        return bool(self.pending_requests(session_id)) or session_id in self._recovery_sessions

    # 检查权限；ASK 只等待同一个 Future，用户未回复时不会制造工具失败或新模型步
    async def check_and_wait(
        self,
        tool_use_id: str,
        tool_name: str,
        params: dict[str, Any],
        session_id: str,
        event_emitter: Callable[[dict[str, Any]], Awaitable[None]],
        *,
        run_id: str = "",
        workspace: Path | None = None,
        cwd: Path | None = None,
        checkpoint_path: Path | None = None,
    ) -> tuple[bool, str]:
        """返回 (是否允许, 决策)，并确保同一 tool_use_id 只发一次请求。"""
        self._expire_due_requests()
        policy = self._policies.get(tool_name)

        # 同一 tool_use_id 的既有终态优先于默认策略和缓存，避免恢复时把明确 deny
        # 变成 allow，或把已经批准的 allow_once 重新判成默认 deny。
        resolved = self._history.get(tool_use_id)
        if resolved is not None:
            return self._decision_result(resolved)

        # 已经创建的 pending 必须继续等待原审批，模式切换不能替它自动批准。
        existing_pending = self._pending.get(tool_use_id)
        # 所有静态规则只由 policy.evaluate 判断；管理器仅负责把 ASK 交给 Future。
        mode = self.get_mode(session_id)
        interaction = self.get_interaction(session_id)
        evaluation = (
            PolicyEvaluation(PermissionDecision.ASK, existing_pending.reason or None)
            if existing_pending is not None
            else evaluate_with_reason(
                tool_name,
                params,
                policy,
                workspace=workspace,
                cwd=cwd,
                mode=mode,
            )
        )
        static_decision = evaluation.decision
        # Full Access 只自动放行 evaluate 已确认安全的调用；workspace 外 bash
        # 会返回 ASK，必须继续走正常审批而不是被静默改写成 policy deny。
        if (
            mode == PermissionMode.FULL_ACCESS
            and existing_pending is None
            and static_decision == PermissionDecision.ALLOW
        ):
            return True, "full_access"
        if static_decision == PermissionDecision.ALLOW:
            return True, "auto_allow"
        if static_decision == PermissionDecision.DENY:
            if evaluation.reason is not None:
                self._remember_terminal_reason(
                    tool_use_id=tool_use_id,
                    tool_name=tool_name,
                    params=params,
                    session_id=session_id,
                    decision="policy",
                    reason=evaluation.reason,
                    run_id=run_id,
                    checkpoint_path=checkpoint_path,
                )
            return False, "policy"

        # 无人值守运行不能创建一个永远没有 TUI/客户端回答的 Future；已有
        # pending 必须继续等待原审批，保证交互模式切换不会偷偷批准或取消它。
        if (
            existing_pending is None
            and static_decision == PermissionDecision.ASK
            and interaction == PermissionInteraction.UNATTENDED
        ):
            if evaluation.reason is not None:
                self._remember_terminal_reason(
                    tool_use_id=tool_use_id,
                    tool_name=tool_name,
                    params=params,
                    session_id=session_id,
                    decision="unattended",
                    reason=evaluation.reason,
                    run_id=run_id,
                    checkpoint_path=checkpoint_path,
                )
            return False, "unattended"

        loop = asyncio.get_running_loop()
        request = self._pending.get(tool_use_id)
        new_request = request is None
        if request is None:
            request = PendingPermission(
                tool_use_id=tool_use_id,
                run_id=run_id,
                session_id=session_id,
                tool_name=tool_name,
                params=dict(params),
                param_preview=param_preview(tool_name, params),
                created_at=_now(),
                expires_at=None,
                reason=evaluation.reason or "",
                checkpoint_path=str(checkpoint_path) if checkpoint_path is not None else "",
            )
            if self._timeout_s > 0:
                request.expires_at = datetime.datetime.fromtimestamp(
                    datetime.datetime.now(UTC).timestamp() + self._timeout_s,
                    UTC,
                ).isoformat()
            self._pending[tool_use_id] = request
        elif request.future is None:
            # 进程重启或 run 被中断后重新接管同一请求，不重复广播 permission.requested
            request.future = loop.create_future()

        if request.future is None:
            request.future = loop.create_future()
        if new_request:
            await event_emitter(
                {
                    "type": "permission.requested",
                    "tool_use_id": tool_use_id,
                    "tool_name": tool_name,
                    "params": dict(params),
                    "param_preview": request.param_preview,
                    "session_id": session_id,
                    "ts": _now(),
                }
            )

        try:
            if self._timeout_s > 0:
                await asyncio.wait_for(asyncio.shield(request.future), timeout=self._timeout_s)
            else:
                await request.future
        except TimeoutError:
            # 超时只产生独立的 expired 终态；不伪装成用户拒绝，也不接受之后的迟到批准
            self._finish_request(request, status="expired", decision="timeout", reason="timeout")
            if not request.future.done():
                request.future.set_result("__timeout__")
            logger.info("permission: timeout tool_use_id=%s tool=%s", tool_use_id, tool_name)
            return False, "timeout"
        except asyncio.CancelledError:
            # run 被中断时保留 pending 记录，供重启后的 permission.respond 接管；Future 不跨进程保存
            request.future = None
            raise

        raw = request.decision or (
            request.future.result() if request.future is not None else "__interrupted__"
        )
        request.future = None
        self._pending.pop(tool_use_id, None)
        self._history[tool_use_id] = request
        if raw == "__timeout__":
            return False, "timeout"
        if raw in ("__cancelled__", "__interrupted__"):
            return False, raw.removeprefix("__").removesuffix("__")
        return self._decision_result(request)

    # 接收客户端审批回复并返回可被 UI 消费的幂等 ack
    def respond(self, tool_use_id: str, decision: str) -> PermissionAck:
        """只接受合法且仍 pending 的回复；重复/过期/未知请求不会执行工具。"""
        self._expire_due_requests()
        if decision not in _VALID_RESPONSES:
            return PermissionAck(False, "invalid", f"unsupported permission decision: {decision}")
        request = self._pending.get(tool_use_id)
        if request is None:
            historical = self._history.get(tool_use_id)
            if historical is None:
                logger.warning("permission.respond: unknown tool_use_id=%s", tool_use_id)
                return PermissionAck(
                    False, "unknown", "permission request is no longer available"
                )
            if historical.status == "expired":
                return PermissionAck(
                    False, "expired", "permission request has expired", historical.decision
                )
            return PermissionAck(
                True,
                "duplicate",
                "permission response was already accepted",
                historical.decision,
            )

        if decision == "allow_once" and request.checkpoint_path:
            try:
                write_execution_phase(
                    Path(request.checkpoint_path),
                    ExecutionPhase.APPROVED,
                    permission_decision=decision,
                )
            except OSError:
                # 审批记录仍保留，恢复任务会把检查点问题转为可见失败。
                logger.exception(
                    "permission: failed to persist approved phase tool_use_id=%s",
                    tool_use_id,
                )
            else:
                crash_if("after_permission_approved_saved")
        terminal_status = "granted" if decision == "allow_once" else "denied"
        self._finish_request(
            request,
            status=terminal_status,
            decision=decision,
            reason="explicit",
        )
        if request.future is not None and not request.future.done():
            request.future.set_result(decision)
        elif self._resume_callback is not None:
            # Core 重启后没有原 Future：按 checkpoint 继续原 tool call，不重新调用模型。
            self._schedule_resume(request)
        return PermissionAck(True, "accepted", "permission response accepted", decision)

    # 将请求转为终态并持久化，保留终态用于迟到/重复回复的明确 ack
    def _finish_request(
        self,
        request: PendingPermission,
        *,
        status: str,
        decision: str,
        reason: str,
    ) -> None:
        """更新审批终态；终态记录不再出现在 pending 查询中。"""
        request.status = status
        request.decision = decision
        request.reason = reason
        self._pending.pop(request.tool_use_id, None)
        self._history[request.tool_use_id] = request

    # 将重启后已经越过 expires_at 的 pending 请求转成 timeout 终态
    def _expire_due_requests(self) -> None:
        """恢复状态也遵守原审批期限，避免 Core 重启把过期请求重新放行。"""
        now = datetime.datetime.now(UTC)
        expired: list[PendingPermission] = []
        for request in list(self._pending.values()):
            if not request.expires_at:
                continue
            try:
                expires_at = datetime.datetime.fromisoformat(request.expires_at)
            except (ValueError, TypeError):
                continue
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if expires_at <= now:
                expired.append(request)
        for request in expired:
            self._finish_request(
                request,
                status="expired",
                decision="timeout",
                reason="timeout",
            )
            if request.future is not None and not request.future.done():
                request.future.set_result("__timeout__")

    # 把审批记录转换为工具层的允许/拒绝结论
    @staticmethod
    def _decision_result(request: PendingPermission) -> tuple[bool, str]:
        """统一处理显式拒绝、策略终态、超时和取消的返回语义。"""
        if request.status == "granted" and request.decision in (
            "allow_once",
        ):
            return True, request.decision
        if request.status == "expired":
            return False, "timeout"
        if request.status == "cancelled":
            return False, "cancelled"
        if request.status == "interrupted":
            return False, "interrupted"
        return False, request.decision or "deny_once"

    # 返回某次审批结果的来源，供事件层区分实时确认与 Core 重启后的接管
    def decision_reason(self, tool_use_id: str, fallback: str = "explicit") -> str:
        """恢复记录的明确批准标记为 recovered，其余沿用审批终态原因。"""
        request = self._history.get(tool_use_id) or self._pending.get(tool_use_id)
        if request is None:
            return fallback
        if request.recovered and request.reason == "explicit":
            return "recovered"
        return request.reason or fallback

    # 调度单个恢复任务并去重；后台异常只记录日志，审批终态仍保留在磁盘
    def _schedule_resume(self, request: PendingPermission) -> bool:
        """按 tool_use_id 最多启动一个恢复协程。"""
        if self._resume_callback is None or request.tool_use_id in self._resume_tool_ids:
            return False
        self._resume_tool_ids.add(request.tool_use_id)
        if request.session_id:
            self._recovery_sessions[request.session_id] = (
                self._recovery_sessions.get(request.session_id, 0) + 1
            )

        async def _resume() -> None:
            assert self._resume_callback is not None
            await self._resume_callback(request.to_dict())

        task: asyncio.Task[None] = asyncio.create_task(_resume())
        self._resume_tasks.add(task)

        def _done(completed: asyncio.Task[None]) -> None:
            self._resume_tasks.discard(completed)
            self._resume_tool_ids.discard(request.tool_use_id)
            if request.session_id:
                count = self._recovery_sessions.get(request.session_id, 0) - 1
                if count > 0:
                    self._recovery_sessions[request.session_id] = count
                else:
                    self._recovery_sessions.pop(request.session_id, None)
            error = None if completed.cancelled() else completed.exception()
            if error is not None:
                logger.error(
                    "permission recovery task failed tool_use_id=%s",
                    request.tool_use_id,
                    exc_info=(type(error), error, error.__traceback__),
                )

        task.add_done_callback(_done)
        return True

    # 客户端主动取消 session 的待审批项，使用独立 cancelled 语义
    def cancel_session(self, session_id: str, reason: str = "cancelled") -> None:
        """取消指定 session 的 pending，不把取消伪装成用户 deny。"""
        for request in list(self._pending.values()):
            if request.session_id == session_id:
                self._cancel_request(request, reason)

    # 取消指定 run 的 pending 审批；用于普通用户取消而非 Core shutdown 交接
    def cancel_run(self, run_id: str, reason: str = "cancelled") -> None:
        """把该 run 的待审批项转为 cancelled/interrupted 终态。"""
        for request in list(self._pending.values()):
            if request.run_id == run_id:
                self._cancel_request(request, reason)

    # 返回 run 是否因 shutdown 保留了待审批交接，供 Runner 延迟终态事件
    def defer_run_terminal(self, run_id: str) -> bool:
        """仅对 shutdown 时确实存在 pending 审批的 run 延迟 run.finished。"""
        return run_id in self._suspended_runs

    # 将单个 pending 请求转为取消终态并唤醒当前进程内的等待者
    def _cancel_request(self, request: PendingPermission, reason: str) -> None:
        status = "interrupted" if reason == "interrupted" else "cancelled"
        sentinel = f"__{status}__"
        self._finish_request(
            request,
            status=status,
            decision=status,
            reason=reason,
        )
        if request.future is not None and not request.future.done():
            request.future.set_result(sentinel)

    # 保留所有 pending 状态并丢弃当前进程 Future，供 Core 关闭/重启后重新接管
    def suspend_all(self) -> None:
        """在 daemon 退出前只清理进程对象，不改变可恢复审批的 pending 终态。"""
        for request in self._pending.values():
            if request.run_id:
                self._suspended_runs.add(request.run_id)
            request.future = None
