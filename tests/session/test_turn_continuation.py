"""Tests for internal turn continuation policy."""

from __future__ import annotations

from types import SimpleNamespace

from nanobot.agent.tools.context import RequestContext
from nanobot.bus.events import InboundMessage
from nanobot.session.goal_state import (
    GOAL_STATE_KEY,
    explicit_goal_requested,
)
from nanobot.session.recovery import REQUEST_ORIGIN_METADATA_KEY
from nanobot.session.turn_continuation import (
    INTERNAL_CONTINUATION_KIND_META,
    INTERNAL_CONTINUATION_META,
    INTERNAL_CONTINUATION_RUN_STARTED_AT_META,
    _save_skip_for_turn,
    internal_continuation_run_started_at,
    prepare_continuation,
    select_budget_continuation,
    sustained_goal_continuation_inbound,
)


def test_goal_continuation_preserves_request_identity():
    meta = {
        GOAL_STATE_KEY: {
            "status": "active",
            "objective": "Finish the migration.",
            "ui_summary": "migration",
        },
    }
    session = SimpleNamespace(metadata=meta)
    ctx = SimpleNamespace(
        require_session=lambda: session,
        msg=InboundMessage(
            channel="feishu",
            sender_id="u1",
            chat_id="c1",
            content="start",
            metadata={
                "message_id": "msg-1",
                "origin_message_id": "msg-0",
                "_wants_stream": True,
                "webui": True,
                "original_command": "/goal",
                "goal_requested": True,
            },
        ),
        session_key="feishu:c1",
        request_context=RequestContext(
            channel="feishu", chat_id="c1", message_id="msg-1", turn_id="turn-1",
        ),
        visible_run_started_at=1234.5,
    )

    kind = select_budget_continuation(
        ctx.msg, initial_metadata=meta, current_metadata=meta,
        turn_id="turn-1", successful_tools=[], inbox_empty=True,
    )
    assert kind == "sustained_goal"
    queued = prepare_continuation(ctx, session_metadata=meta, kind=kind)

    assert queued.sender_id == "system:continuation"
    assert queued.metadata[INTERNAL_CONTINUATION_META] is True
    assert queued.metadata[INTERNAL_CONTINUATION_KIND_META] == "sustained_goal"
    assert sustained_goal_continuation_inbound(queued.metadata) is True
    assert queued.metadata[INTERNAL_CONTINUATION_RUN_STARTED_AT_META] == 1234.5
    assert internal_continuation_run_started_at(queued.metadata) == 1234.5
    assert queued.metadata["webui"] is True
    assert queued.metadata["message_id"] == "msg-1"
    assert queued.metadata[REQUEST_ORIGIN_METADATA_KEY] == {
        "message_id": "msg-1", "turn_id": "turn-1",
    }
    assert REQUEST_ORIGIN_METADATA_KEY not in ctx.msg.metadata
    assert queued.metadata["origin_message_id"] == "msg-0"
    assert queued.metadata["_wants_stream"] is True
    assert not explicit_goal_requested(queued.metadata)
    assert "Finish the migration." in queued.content
    assert meta["_sustained_goal_continuation_rounds"] == 1


def test_generic_internal_continuation_is_not_a_sustained_goal_continuation() -> None:
    assert sustained_goal_continuation_inbound({INTERNAL_CONTINUATION_META: True}) is False


def test_internal_continuation_respects_round_limit():
    meta = {
        GOAL_STATE_KEY: {"status": "active", "objective": "x"},
        "_sustained_goal_continuation_rounds": 12,
    }
    msg = InboundMessage(channel="feishu", sender_id="u1", chat_id="c1", content="start")
    assert select_budget_continuation(
        msg, initial_metadata=meta, current_metadata=meta, turn_id="turn-1",
        successful_tools=[], inbox_empty=True,
    ) is None


def test_reworded_objective_does_not_count_as_plan_progress():
    """已完成的步骤随用户任务保留，目标改写本身不延长执行。"""
    msg = InboundMessage(channel="cli", sender_id="u1", chat_id="c1", content="继续修复")
    plan = {"objective": "修复解析错误", "steps": [
        {"title": "复现", "status": "completed"},
        {"title": "修复", "status": "in_progress"},
    ], "turn_id": "previous"}
    updated = {**plan, "objective": "修复解析缺陷", "turn_id": "current"}
    assert select_budget_continuation(
        msg, initial_metadata={"execution_plan": plan}, current_metadata={"execution_plan": updated},
        turn_id="current", successful_tools=["read_file"], inbox_empty=True,
    ) is None


def test_save_skip_unchanged_for_standalone_current_message():
    # [system, history user, current user] with the current user already saved.
    assert _save_skip_for_turn(
        message_metadata=None,
        initial_message_count=3,
        input_persisted_early=True,
    ) == 3
    assert _save_skip_for_turn(
        message_metadata=None,
        initial_message_count=3,
        input_persisted_early=False,
    ) == 2
