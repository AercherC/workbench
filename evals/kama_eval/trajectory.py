"""
确定性轨迹摘要（14A 新增，纯离线模块）。

职责：从 events.jsonl 抽取「过程特征」，区分「A FAIL 后恢复 PASS」与「A FAIL 后继续 FAIL」，
以及识别重复无效动作、权限拒绝与恢复。不做 LLM 语义分析，不自动判断 reasoning 是否正确。

架构位置：位于 Eval 指标层，被 metrics.extract_metrics 调用，结果是单一指标事实来源的一部分。
主要流程：summarize_trajectory(events) → TrajectorySummary（标量指标，可直接并入 TrialResult.metrics）。

设计约束：
- 只统计事件流中可确定性推导的量（section 4.2 的确定性子集）；
- verification_after_edit / final_verification_present 等需要语义判断的指标本期不实现，
  避免引入伪语义分析（见执行方案 14A：仅确定性指标）；
- failure type 在 tool_failure_by_class 中按 error_class 保留，供后续区分
  expected permission denial / test failure / infra failure / tool invocation error。
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from pydantic import BaseModel, Field

# 判定「重复无效动作」的连续相同工具调用阈值（section 4.2 Repeated Failure Rate）
SAME_ACTION_REPEAT_THRESHOLD = 3

# 视为「一次动作完成」的事件类型（用于连续相同动作统计与失败→成功恢复统计）
_ACTION_TYPES = ("tool.call_finished", "tool.call_failed")


class TrajectorySummary(BaseModel):
    """单次 Trial 的确定性过程特征。"""

    # 曾失败的工具，之后又成功调用（视为一次恢复）
    failure_then_success_count: int = 0
    # 连续相同工具名的额外重复次数（Σ (run_len - 1)）
    same_action_repeat_count: int = 0
    # 连续相同工具名的最大长度（≥1）
    max_same_action_repeat: int = 0
    # 被权限拒绝的工具，之后又获得授权（视为权限恢复）
    permission_denial_recovered: int = 0
    # 失败按 error_class 计数（保留 failure type，不在此判定归属）
    tool_failure_by_class: dict[str, int] = Field(default_factory=dict)

    def as_metric_dict(self) -> dict[str, float | int]:
        """导出为纯标量指标（不含嵌套 dict），可安全并入 TrialResult.metrics
        与 report.md 的 metrics 行，避免破坏 baseline_results 的逗号切分解析。"""
        return {
            "failure_then_success_count": self.failure_then_success_count,
            "same_action_repeat_count": self.same_action_repeat_count,
            "max_same_action_repeat": self.max_same_action_repeat,
            "permission_denial_recovered": self.permission_denial_recovered,
        }


def _action_sequence(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按原始顺序还原「动作完成」事件（call_finished / call_failed）。"""
    return [e for e in events if e.get("type") in _ACTION_TYPES]


def summarize_trajectory(events: list[dict[str, Any]]) -> TrajectorySummary:
    """从事件流确定性抽取过程特征。

    不做 LLM 语义分析；只统计失败、恢复、重复动作与权限拒绝/恢复。
    """
    summary = TrajectorySummary()
    by_class: Counter = Counter()

    for e in events:
        t = e.get("type")
        if t == "tool.call_failed":
            ec = e.get("error_class") or "unknown"
            by_class[ec] += 1
        elif t in ("permission.denied", "permission.granted"):
            continue  # 在顺序遍历中专门处理

    # ---- 失败→成功 恢复：按工具名，失败之后又成功调用，每个工具只计一次 ----
    seen_failure_for: set[str] = set()
    for e in _action_sequence(events):
        name = e.get("tool_name")
        if not name:
            continue
        if e.get("type") == "tool.call_failed":
            seen_failure_for.add(name)
        elif e.get("type") == "tool.call_finished" and name in seen_failure_for:
            summary.failure_then_success_count += 1
            seen_failure_for.discard(name)

    # ---- 连续相同工具名（重复无效动作）统计 ----
    prev_name: str | None = None
    run_len = 0
    for e in _action_sequence(events):
        name = e.get("tool_name")
        if not name:
            continue
        if name == prev_name:
            run_len += 1
            summary.same_action_repeat_count += 1
            if run_len > summary.max_same_action_repeat:
                summary.max_same_action_repeat = run_len
        else:
            prev_name = name
            run_len = 1
    if summary.max_same_action_repeat == 0 and _action_sequence(events):
        summary.max_same_action_repeat = 1

    # ---- 权限拒绝→授权 恢复：按工具名，拒绝之后又获得授权 ----
    denied_seen: set[str] = set()
    for e in events:
        t = e.get("type")
        name = e.get("tool_name")
        if not name:
            continue
        if t == "permission.denied":
            denied_seen.add(name)
        elif t == "permission.granted" and name in denied_seen:
            summary.permission_denial_recovered += 1
            denied_seen.discard(name)

    summary.tool_failure_by_class = dict(by_class)
    return summary
