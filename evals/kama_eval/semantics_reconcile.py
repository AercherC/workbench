"""
语义对账工具（Action Semantics 一致性对账，Phase 3）。

职责：把**离线 trace 分析**（唯一评分权威）与**运行时 semantics.snapshot 事件**
（第二数据源）做一致性对账，输出对账报告。

设计约束（Phase 3 方案 §3.6，拍板确认）：
- 评分**只信离线**：本工具不参与 trace_analyzer 的任何评分路径，对账不一致只产生
  告警、**绝不改变分数**；
- trace 里没有 semantics.snapshot（旧 trace / 异常中断的 run / tracker 被禁用）时返回
  ``status="no_snapshot"``——这是正常情况，不是错误，该 run 仍可完整离线评测；
- 字段映射口径（两侧必须同口径才可比）：
  * verification_events：离线 = test.finished 计数；运行时 = 验证动作成功次数；
  * max_same_tool_failure_streak：离线按**调用去重**（同 tool_use_id 的内部重试只计一次，
    与 Tracker 口径对齐）后取同工具连续失败峰值；
  * structured_mutation_attempts：离线 = 结构化写工具的 tool.called 次数；
  * verified_after_structured_mutation：无结构化尝试时两侧均为 None（不适用）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from evals.kama_eval.trace_analyzer import _is_structured_mutation
from evals.kama_eval.trace_schema import TraceRecord


@dataclass
class ReconcileReport:
    """单次 run 的对账结果：状态 + 逐字段 finding（不一致项即告警，不影响评分）。"""

    run_id: str
    # "match" | "mismatch" | "no_snapshot"（no_snapshot 为正常情况，非错误）
    status: str
    findings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def mismatches(self) -> list[dict[str, Any]]:
        return [f for f in self.findings if not f.get("match", True)]


# 从原始事件流中提取 semantics.snapshot 载荷；不存在时返回 None（正常）
def find_snapshot(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    """扫描 events.jsonl 的原始事件 list，返回最后一条 semantics.snapshot 的 snapshot 字段。"""
    snapshot: dict[str, Any] | None = None
    for ev in events:
        if ev.get("type") == "semantics.snapshot":
            snap = ev.get("snapshot")
            snapshot = snap if isinstance(snap, dict) else None
    return snapshot


# 离线侧：从 trace 记录推导与 snapshot 同口径的对照量（复用 analyzer 的派生谓词）
def offline_metrics(records: list[TraceRecord]) -> dict[str, Any]:
    verification_events = sum(1 for r in records if r.type == "test.finished")
    # 失败调用序列：按 tool_use_id 折叠同一次调用的内部重试（与 Tracker 去重口径一致）
    fail_calls: list[tuple[str, str]] = []  # (tool, tool_use_id)，按事件顺序
    for r in records:
        if r.type != "tool.failed":
            continue
        uid = str((r.extra or {}).get("tool_use_id", id(r)))
        if fail_calls and fail_calls[-1] == (str(r.tool), uid):
            continue  # 同一次调用的重试事件
        fail_calls.append((str(r.tool), uid))
    # 同工具连续失败峰值（不同工具打断链）
    best = 0
    cur_tool: str | None = None
    cur_len = 0
    for tool, _uid in fail_calls:
        if tool == cur_tool:
            cur_len += 1
        else:
            cur_tool, cur_len = tool, 1
        best = max(best, cur_len)
    edit_count = sum(
        1 for r in records if r.type == "tool.called" and _is_structured_mutation(str(r.tool))
    )
    verified_after: bool | None = None
    if edit_count > 0:
        last_edit = max(
            i for i, r in enumerate(records)
            if r.type == "tool.called" and _is_structured_mutation(str(r.tool))
        )
        verified_after = any(r.type == "test.finished" for r in records[last_edit + 1:])
    return {
        "verification_events": verification_events,
        "max_same_tool_failure_streak": best,
        "structured_mutation_attempts": edit_count,
        "verified_after_structured_mutation": verified_after,
    }


# 主入口：离线指标 × 运行时快照逐字段对账
def reconcile(records: list[TraceRecord], snapshot: dict[str, Any] | None) -> ReconcileReport:
    """对账离线分析与 runtime snapshot；snapshot 缺失返回 no_snapshot（正常，非错误）。"""
    run_id = records[0].run_id if records else ""
    if snapshot is None:
        return ReconcileReport(run_id=run_id, status="no_snapshot", findings=[])
    offline = offline_metrics(records)
    findings: list[dict[str, Any]] = []
    for key, expected in offline.items():
        actual: Any = snapshot.get(key)
        match = expected == actual
        findings.append({
            "field": key,
            "offline": expected,
            "runtime": actual,
            "match": match,
        })
    # RetrySafety 只存储、不消费：仅检查快照携带了计数（对账不校验其与行为的因果）
    findings.append({
        "field": "retry_safety_counts_present",
        "offline": "n/a (storage only)",
        "runtime": isinstance(snapshot.get("retry_safety_counts"), dict),
        "match": isinstance(snapshot.get("retry_safety_counts"), dict),
    })
    status = "match" if all(f["match"] for f in findings) else "mismatch"
    return ReconcileReport(run_id=run_id, status=status, findings=findings)


# 便捷入口：events.jsonl 原始事件 → 归一化 trace → 对账
def reconcile_events(events: list[dict[str, Any]]) -> ReconcileReport:
    from evals.kama_eval.trace_schema import normalize_events

    return reconcile(normalize_events(events), find_snapshot(events))


__all__ = ["ReconcileReport", "find_snapshot", "offline_metrics", "reconcile", "reconcile_events"]
