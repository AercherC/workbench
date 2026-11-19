"""在片段预算边界选择续跑，并准备由 Gateway 提交会话后入队的消息。"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any, Literal, Mapping, MutableMapping

from nanobot.security.workspace_access import WORKSPACE_SCOPE_METADATA_KEY
from nanobot.session.automation_turns import automation_history_overrides
from nanobot.session.execution_plan import execution_plan_from_metadata, execution_plan_owned_by
from nanobot.session.goal_state import goal_state_runtime_lines, sustained_goal_active
from nanobot.session.recovery import REQUEST_ORIGIN_METADATA_KEY

if TYPE_CHECKING:
    from nanobot.agent.loop import TurnContext
    from nanobot.bus.events import InboundMessage

INTERNAL_CONTINUATION_META = "_internal_continuation"
INTERNAL_CONTINUATION_KIND_META = "_internal_continuation_kind"
INTERNAL_CONTINUATION_PENDING_META = "_internal_continuation_pending"
INTERNAL_CONTINUATION_RUN_STARTED_AT_META = "_internal_continuation_run_started_at"
SKIP_USER_PERSIST_META = "_skip_user_persist"

_GOAL_CONTINUATION_KIND = "sustained_goal"
_PLAN_CONTINUATION_KIND = "execution_plan"
ContinuationKind = Literal["sustained_goal", "execution_plan"]
_GOAL_CONTINUATION_SENDER = "system:continuation"
_GOAL_CONTINUATION_ROUNDS_KEY = "_sustained_goal_continuation_rounds"
_MAX_GOAL_CONTINUATION_ROUNDS = 12
_STRIPPED_INBOUND_META_KEYS = {
    INTERNAL_CONTINUATION_PENDING_META,
    "goal_requested",
    "original_command",
}


def internal_continuation_inbound(metadata: Mapping[str, Any] | None) -> bool:
    """True for an inbound message created by an internal continuation policy."""
    return bool(metadata and metadata.get(INTERNAL_CONTINUATION_META) is True)


def sustained_goal_continuation_inbound(metadata: Mapping[str, Any] | None) -> bool:
    """True only for an internal continuation owned by sustained-goal policy."""
    return bool(
        internal_continuation_inbound(metadata)
        and metadata
        and metadata.get(INTERNAL_CONTINUATION_KIND_META) == _GOAL_CONTINUATION_KIND
    )


def execution_plan_continuation_inbound(metadata: Mapping[str, Any]) -> bool:
    """识别 Gateway 为普通计划排入的唯一额外执行片段。"""
    return internal_continuation_inbound(metadata) and metadata.get(INTERNAL_CONTINUATION_KIND_META) == _PLAN_CONTINUATION_KIND


def select_budget_continuation(
    msg: InboundMessage,
    *,
    initial_metadata: Mapping[str, object],
    current_metadata: Mapping[str, object],
    turn_id: str | None,
    successful_tools: list[str],
    inbox_empty: bool,
) -> ContinuationKind | None:
    """普通计划须在本次授权请求中取得进展，且每个请求只额外续跑一次。"""
    if not execution_plan_continuation_inbound(msg.metadata) and _goal_continuation_available(current_metadata):
        return _GOAL_CONTINUATION_KIND
    if (
        not msg.is_user_input or msg.channel == "system"
        or internal_continuation_inbound(msg.metadata) or not inbox_empty
        or automation_history_overrides(msg.metadata)[1]
        or not any(tool != "update_plan" for tool in successful_tools)
    ):
        return None
    plan = execution_plan_owned_by(current_metadata, turn_id)
    if plan is None or not any(step.status in {"pending", "in_progress"} for step in plan.steps):
        return None
    if any(step.status == "blocked" for step in plan.steps):
        return None
    initial = execution_plan_from_metadata(initial_metadata)
    # 目标改写、步骤重排与删除待办都不会让旧完成项重新计入进展。
    completed_before = {step.title for step in initial.steps if step.status == "completed"} if initial else set()
    progressed = any(step.status == "completed" and step.title not in completed_before for step in plan.steps)
    return _PLAN_CONTINUATION_KIND if progressed else None


def internal_continuation_pending(metadata: Mapping[str, Any] | None) -> bool:
    """True when the current turn scheduled an invisible continuation slice."""
    return bool(metadata and metadata.get(INTERNAL_CONTINUATION_PENDING_META) is True)


def internal_continuation_run_started_at(metadata: Mapping[str, Any] | None) -> float | None:
    """Return the user-visible run start propagated across continuation slices."""
    if not metadata:
        return None
    value = metadata.get(INTERNAL_CONTINUATION_RUN_STARTED_AT_META)
    if not isinstance(value, int | float):
        return None
    started_at = float(value)
    return started_at if started_at > 0 else None


def should_persist_user_message(metadata: Mapping[str, Any] | None) -> bool:
    """Return whether this inbound message should be persisted as user input."""
    if metadata and metadata.get(SKIP_USER_PERSIST_META) is True:
        return False
    return not internal_continuation_inbound(metadata)


def prepare_continuation(
    ctx: TurnContext, *, session_metadata: Mapping[str, Any], kind: ContinuationKind,
) -> InboundMessage:
    """构造已选定的续跑；持续目标的轮次随当前片段一并提交。"""
    session = ctx.require_session()
    metadata = _internal_continuation_metadata(
        ctx.msg.metadata,
        run_started_at=ctx.visible_run_started_at,
        kind=kind,
    )
    request = ctx.request_context
    assert request is not None and request.turn_id is not None
    metadata[REQUEST_ORIGIN_METADATA_KEY] = {
        "message_id": request.message_id,
        "turn_id": request.turn_id,
    }
    if kind == _GOAL_CONTINUATION_KIND:
        content = _goal_continuation_prompt(session_metadata)
        session.metadata[_GOAL_CONTINUATION_ROUNDS_KEY] = _goal_continuation_rounds(session_metadata) + 1
    else:
        if request.workspace_scope is not None:
            # 续跑继承原请求解析出的项目和访问模式。
            metadata[WORKSPACE_SCOPE_METADATA_KEY] = request.workspace_scope.metadata()
        content = (
            "Continue the same user request from the saved execution checklist. "
            "Keep the original scope, avoid repeating completed actions, and report any remaining work."
        )
    return dataclasses.replace(
        ctx.msg,
        sender_id=_GOAL_CONTINUATION_SENDER,
        content=content,
        media=[],
        metadata=metadata,
        session_key_override=ctx.session_key,
        require_existing_session=True if kind == _PLAN_CONTINUATION_KIND else ctx.msg.require_existing_session,
        session_generation=session.generation if kind == _PLAN_CONTINUATION_KIND else ctx.msg.session_generation,
    )


def prepare_save_boundary(ctx: TurnContext) -> None:
    """Prepare continuation bookkeeping and the history append boundary."""
    metadata = ctx.require_session().metadata
    if not sustained_goal_active(metadata):
        reset_goal_continuation_rounds(metadata)

    assert ctx.transcript_input is not None
    ctx.save_skip = _save_skip_for_turn(
        message_metadata=ctx.msg.metadata,
        initial_message_count=ctx.transcript_input.message_count,
        input_persisted_early=ctx.input_persisted_early,
    )


def reset_goal_continuation_rounds(metadata: MutableMapping[str, Any]) -> None:
    """Start a newly created or replaced goal with a fresh continuation budget."""
    metadata.pop(_GOAL_CONTINUATION_ROUNDS_KEY, None)


def _save_skip_for_turn(
    *,
    message_metadata: Mapping[str, Any] | None,
    initial_message_count: int,
    input_persisted_early: bool,
) -> int:
    """恢复与续跑复用输入持久化规则，避免重复写入用户消息。"""
    if not input_persisted_early and should_persist_user_message(message_metadata):
        return initial_message_count - 1
    return initial_message_count


def _goal_continuation_available(session_metadata: Mapping[str, Any]) -> bool:
    """持续目标仍活跃且尚有续跑轮次时，沿用目标模式。"""
    return sustained_goal_active(session_metadata) and _goal_continuation_rounds(session_metadata) < _MAX_GOAL_CONTINUATION_ROUNDS


def _goal_continuation_rounds(session_metadata: Mapping[str, Any]) -> int:
    """读取已用轮次，兼容旧会话保存的数字字符串。"""
    try:
        return int(session_metadata.get(_GOAL_CONTINUATION_ROUNDS_KEY) or 0)
    except (TypeError, ValueError):
        return 0


def _internal_continuation_metadata(
    message_metadata: Mapping[str, Any] | None,
    *,
    run_started_at: float | None = None,
    kind: ContinuationKind,
) -> dict[str, Any]:
    metadata = dict(message_metadata or {})
    metadata[INTERNAL_CONTINUATION_META] = True
    metadata[INTERNAL_CONTINUATION_KIND_META] = kind
    if run_started_at is not None:
        metadata[INTERNAL_CONTINUATION_RUN_STARTED_AT_META] = float(run_started_at)
    for key in _STRIPPED_INBOUND_META_KEYS:
        metadata.pop(key, None)
    return metadata


def _goal_continuation_prompt(metadata: Mapping[str, Any] | None) -> str:
    """持续目标沿用同一续跑指令，并附上可用的目标内容。"""
    lines = goal_state_runtime_lines(metadata)
    goal = "\n\n" + "\n".join(lines) + "\n\n" if lines else " "
    return (
        "Continue the active sustained goal after the previous turn reached "
        f"its tool-call budget.{goal}Continue from the saved context. Do not mention "
        "the continuation boundary to the user. Use tools as needed, and call "
        "update_goal with action='complete' when the objective is truly finished."
    )
