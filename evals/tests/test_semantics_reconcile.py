"""
语义对账工具测试（Phase 3，随 evals/tests 运行，不进 tests/ 门禁）。

职责：验证 semantics_reconcile 的字段映射与状态判定，以及关键回归边界——
semantics.snapshot 事件透传不改分析器评分、无快照的 trace 仍可完整对账（no_snapshot）。
"""

from __future__ import annotations

from typing import Any

from evals.kama_eval.semantics_reconcile import (
    find_snapshot,
    offline_metrics,
    reconcile,
    reconcile_events,
)
from evals.kama_eval.trace_analyzer import analyze_run
from evals.kama_eval.trace_schema import normalize_events

# --- helpers -----------------------------------------------------------------


def _ev(etype: str, **fields: Any) -> dict[str, Any]:
    fields.setdefault("run_id", "r1")
    fields.setdefault("ts", "t")
    fields["type"] = etype
    return fields


def _base_events() -> list[dict[str, Any]]:
    """写文件（1 次失败重试 + 1 次成功）→ pytest 验证 → 结束。"""
    return [
        _ev("run.started", goal="g"),
        _ev("step.started", step=1),
        _ev("tool.call_started", tool_use_id="u1", tool_name="write_file", params={"path": "a"}),
        _ev(
            "tool.call_failed",
            tool_use_id="u1",
            tool_name="write_file",
            error_class="schema_error",
            error_message="bad",
            elapsed_ms=1,
        ),
        _ev(
            "tool.call_failed",
            tool_use_id="u1",
            tool_name="write_file",
            error_class="schema_error",
            error_message="bad",
            elapsed_ms=2,
        ),
        _ev("step.started", step=2),
        _ev("tool.call_started", tool_use_id="u2", tool_name="write_file", params={"path": "a"}),
        _ev(
            "tool.call_finished",
            tool_use_id="u2",
            tool_name="write_file",
            elapsed_ms=3,
            output="ok",
        ),
        _ev(
            "tool.call_started", tool_use_id="u3", tool_name="bash", params={"command": "pytest -q"}
        ),
        _ev(
            "tool.call_finished",
            tool_use_id="u3",
            tool_name="bash",
            elapsed_ms=4,
            output="1 passed",
        ),
        _ev("run.finished", status="success", reason=None, steps=2),
    ]


def _snapshot(**overrides: Any) -> dict[str, Any]:
    snap: dict[str, Any] = {
        "strict_failure_streak": 0,
        "max_strict_failure_streak": 1,
        "max_same_tool_failure_streak": 1,  # u1 两次失败事件同 tool_use_id → 折叠为 1 次调用
        "total_failures": 1,
        "signatures": [{"tool": "write_file", "error_class": "schema_error", "count": 1}],
        "signature_window": 50,
        "dirty": True,
        "verified_since_mutation": True,  # 最后一次成功写之后有 pytest 成功
        "structured_mutations": 1,
        "structured_mutation_attempts": 2,  # u1 + u2 两次写尝试
        "verified_after_structured_mutation": True,
        "verification_events": 1,
        "finish_notified": True,
    }
    snap.update(overrides)
    return snap


def _snapshot_event(snap: dict[str, Any]) -> dict[str, Any]:
    return _ev("semantics.snapshot", run_id="r1", snapshot=snap, ts="t")


# --- 测试 ---------------------------------------------------------------------


def test_find_snapshot_returns_last() -> None:
    events = _base_events()
    assert find_snapshot(events) is None
    events.append(_snapshot_event(_snapshot()))
    assert find_snapshot(events) == _snapshot()


def test_reconcile_without_snapshot_is_no_snapshot() -> None:
    records = normalize_events(_base_events())
    report = reconcile(records, None)
    assert report.status == "no_snapshot"
    assert report.mismatches == []


def test_reconcile_match_with_correct_snapshot() -> None:
    events = _base_events()
    events.append(_snapshot_event(_snapshot()))
    report = reconcile_events(events)
    assert report.status == "match", report.findings


def test_reconcile_flags_mismatch_without_changing_anything() -> None:
    events = _base_events()
    events.append(_snapshot_event(_snapshot(verification_events=99)))
    report = reconcile_events(events)
    assert report.status == "mismatch"
    bad = [f for f in report.mismatches if f["field"] == "verification_events"]
    assert bad and bad[0]["runtime"] == 99
    # 对账是只读旁路：不改变 trace 与离线指标
    assert offline_metrics(normalize_events(_base_events()))["verification_events"] == 1


def test_offline_metrics_dedup_internal_retries() -> None:
    # u1 的两次 tool.failed 是同一次调用的内部重试 → 同工具失败峰值应为 1（调用级）
    records = normalize_events(_base_events())
    m = offline_metrics(records)
    assert m["max_same_tool_failure_streak"] == 1
    assert m["verification_events"] == 1
    assert m["structured_mutation_attempts"] == 2
    assert m["verified_after_structured_mutation"] is True


def test_snapshot_passthrough_does_not_change_scores() -> None:
    """关键回归：trace 中有无 semantics.snapshot，analyze_run 评分必须逐字节一致。"""
    events = _base_events()
    without = analyze_run(normalize_events(events), None)
    with_snap = analyze_run(normalize_events(events + [_snapshot_event(_snapshot())]), None)
    assert without.score_total == with_snap.score_total
    assert without.score_breakdown == with_snap.score_breakdown
    assert without.patterns == with_snap.patterns
    assert without.repeated_failure_max_run == with_snap.repeated_failure_max_run
    assert without.verified_after_edit == with_snap.verified_after_edit
