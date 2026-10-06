"""
Trace 分析器（双维度评测 Phase B）。

职责：从 trace.jsonl（+ plan.json + workspace 变更清单）确定性推导执行轨迹质量指标、
检测反模式（无计划执行 / 未验证完成 / 循环失败 / 计划漂移），并给出 100 分制评分。
架构位置：位于 Eval Trace 层，纯离线，输入产物由 recorder 落盘。

设计约束（延续 14A 原则）：
- 全部确定性推导，不做 LLM 语义分析；「回答质量」「计划合理性」用确定性代理指标
  （是否产出最终回答 / 是否该规划时规划），不做内容判断；
- 状态正确性（单 active / completed 终态 / 依赖顺序）是对 Runtime 约束的**复核**：
  Phase 2 后运行时本应拒绝非法迁移，分析器检出非零即 Runtime 约束被突破的证据；
- 评分权重来自方案 §11：Result 40 / Planning 20 / Execution 25 / Runtime Discipline 15。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from evals.kama_eval.trace_schema import TraceRecord
from kama_claude.core.actions.semantics import ActionKind, profile_action

# 连续同工具失败达到该次数判 Repeated Failure（与 trajectory.py 口径一致）
REPEATED_FAILURE_THRESHOLD = 3

# 只读动作集合（用于「先获取上下文」判定，与 activity 层 exploring 语义一致）
_CONTEXT_ACTIONS = {"exploring", "planning"}


# 编辑工具判定：从语义画像派生（Phase 3 起 profile_action 为唯一权威入口，
# 本模块不再维护独立的 _MUTATING_TOOLS 表；与 Observer.is_structured_mutation 同口径）。
# trace.tool.called 记录只有工具名（参数仅存 params_keys），但 WRITE 判定不依赖参数，
# 故传空参数即可。公开命名：semantics_reconcile 需要复用同口径谓词。
def is_structured_write_tool(tool: str) -> bool:
    return profile_action(tool, {}).kind is ActionKind.WRITE


class TraceMetrics(BaseModel):
    """单次 run 的轨迹质量分析结果（指标 + 反模式 + 评分）。"""

    # --- planning ---
    plan_created: bool = False
    plan_updated_count: int = 0
    task_count: int = 0
    criteria_coverage: float | None = None
    dependency_count: int = 0
    # --- runtime 约束复核 ---
    single_active_violations: int = 0
    terminal_violations: int = 0
    dependency_order_violations: int = 0
    # --- tool usage ---
    tool_calls: int = 0
    tool_failed: int = 0
    tool_success_rate: float = 1.0
    repeated_failure_max_run: int = 0
    edit_count: int = 0
    # --- execution discipline ---
    context_first: bool = True
    verified_after_edit: bool | None = None  # 无修改时 None（不适用）
    verification_events: int = 0
    error_adjustment: bool | None = None  # 无失败时 None（不适用）
    # --- patterns & score ---
    patterns: list[str] = Field(default_factory=list)
    score_breakdown: dict[str, int] = Field(default_factory=dict)
    score_total: int = 0


def _load_plan(plan_path: str | Path | None) -> dict[str, Any] | None:
    if plan_path is None:
        return None
    try:
        data = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) and data.get("tasks") else None


def _consecutive_failures(records: list[TraceRecord]) -> int:
    """最长连续同工具失败长度。"""
    best = 0
    cur_name: str | None = None
    cur_len = 0
    for r in records:
        if r.type == "tool.failed":
            if r.tool == cur_name:
                cur_len += 1
            else:
                cur_name = r.tool
                cur_len = 1
            best = max(best, cur_len)
        elif r.type == "tool.finished":
            cur_name, cur_len = None, 0
    return best


def _state_violations(
    records: list[TraceRecord],
    plan: dict[str, Any] | None,
    plan_run_id: str | None = None,
) -> tuple[int, int, int]:
    """从 trace + plan 复核运行时状态约束，返回 (单active违例, 终态违例, 依赖顺序违例)。

    Phase 2 后运行时本应拒绝非法迁移；本函数是对 Runtime 约束的独立复核，
    检出非零即「Runtime 约束被突破」的证据（Runtime Verification）。

    按 run_id 分组后逐组检查：子 agent 的桥接事件（run_id 为子 run）与父 run 的
    task.* 序列互不干扰，避免父子任务 id 撞号造成单 active 误报。
    依赖顺序检查只作用于 plan 所属的 run（plan_run_id 为 None 时对所有组生效）。
    """
    groups: dict[str, list[TraceRecord]] = {}
    for r in records:
        groups.setdefault(r.run_id, []).append(r)
    if not groups:
        return 0, 0, 0

    deps_by_task: dict[int, list[int]] = {}
    if plan:
        for t in plan.get("tasks", []):
            try:
                deps_by_task[int(t["id"])] = [int(x) for x in t.get("depends_on", [])]
            except (KeyError, TypeError, ValueError):
                continue

    single = 0
    terminal = 0
    order = 0
    for run_id, group in groups.items():
        in_progress: set[int] = set()
        completed_seen: set[int] = set()
        started_at: dict[int, int] = {}
        completed_at: dict[int, int] = {}

        for i, r in enumerate(group):
            if r.type == "task.started" and r.task_id is not None:
                if in_progress:
                    single += 1  # 进入 in_progress 时已有其他任务在执行 → 单 active 被突破
                if r.task_id in completed_seen:
                    terminal += 1  # 曾 completed 的任务又 started → 终态被突破
                in_progress.add(r.task_id)
                started_at.setdefault(r.task_id, i)
            elif r.type == "task.completed" and r.task_id is not None:
                if r.task_id in completed_seen:
                    terminal += 1  # completed 重复出现
                completed_seen.add(r.task_id)
                in_progress.discard(r.task_id)
                completed_at.setdefault(r.task_id, i)

        # 依赖顺序违例：某任务 started 时，其任一依赖尚未（或在其之后才）completed。
        # 仅对 plan 所属的 run 生效（其他 run 的任务序列不归属这份 plan）。
        if plan and (plan_run_id is None or run_id == plan_run_id):
            for tid, start_idx in started_at.items():
                for dep in deps_by_task.get(tid, []):
                    dep_done = completed_at.get(dep)
                    if dep_done is None or dep_done > start_idx:
                        order += 1
                        break
    return single, terminal, order


def analyze_run(
    trace: list[TraceRecord],
    plan: dict[str, Any] | None,
    *,
    requires_planning: bool | None = None,
    changed_files: list[str] | None = None,
    plan_run_id: str | None = None,
) -> TraceMetrics:
    """分析单次 run 的 trace，输出指标、反模式与评分。

    - requires_planning: case 是否声明「应规划」（diag_planning 等）；None 表示不判定规划适当性。
    - changed_files: workspace 变更文件清单（changed+added），供 plan drift 检测。
    - plan_run_id: plan.json 所属的 run id；子 agent 桥接事件混入父 trace 时，
      状态复核按 run_id 分组进行，依赖顺序只对 plan 所属 run 生效。
    """
    m = TraceMetrics()
    if plan:
        tasks = plan.get("tasks", [])
        m.plan_created = True
        m.task_count = len(tasks)
        m.dependency_count = sum(len(t.get("depends_on", [])) for t in tasks)
        if tasks:
            with_criteria = sum(1 for t in tasks if str(t.get("completion_criteria", "")).strip())
            m.criteria_coverage = round(with_criteria / len(tasks), 2)
    # plan.json 缺失但 trace 中存在 plan.created（如计划未含任务明细）同样视为已规划
    if any(r.type == "plan.created" for r in trace):
        m.plan_created = True

    types = [r.type for r in trace]
    m.plan_updated_count = types.count("plan.updated")
    tool_started = [r for r in trace if r.type == "tool.called"]
    finished = [r for r in trace if r.type == "tool.finished"]
    failed = [r for r in trace if r.type == "tool.failed"]
    m.tool_calls = len(tool_started)
    m.tool_failed = len(failed)
    m.tool_success_rate = round(len(finished) / m.tool_calls, 2) if m.tool_calls else 1.0
    m.edit_count = sum(1 for r in tool_started if is_structured_write_tool(r.tool))
    m.verification_events = types.count("test.finished")
    m.repeated_failure_max_run = _consecutive_failures(trace)

    # 上下文先行：第一个工具动作是只读/规划类
    if tool_started:
        m.context_first = tool_started[0].action in _CONTEXT_ACTIONS

    # 修改后验证：最后一个编辑工具（结构化写）之后是否出现过 test.finished
    if m.edit_count > 0:
        last_edit_idx = max(
            i
            for i, r in enumerate(trace)
            if r.type == "tool.called" and is_structured_write_tool(r.tool)
        )
        m.verified_after_edit = any(r.type == "test.finished" for r in trace[last_edit_idx + 1 :])
    else:
        m.verified_after_edit = None

    # 错误调整：出现失败后，是否最终有成功的后续动作（换路或重试成功）
    if failed:
        last_fail_idx = max(i for i, r in enumerate(trace) if r.type == "tool.failed")
        m.error_adjustment = any(
            r.type
            in (
                "tool.finished",
                "plan.created",
                "plan.updated",
                "task.started",
                "task.completed",
            )
            for r in trace[last_fail_idx + 1 :]
        )

    m.single_active_violations, m.terminal_violations, dep_order = _state_violations(
        trace, plan, plan_run_id
    )
    m.dependency_order_violations = dep_order
    # --- 反模式检测（方案 §9） ---
    patterns: list[str] = []
    if requires_planning is True and not m.plan_created:
        patterns.append("planning_failure")
    if requires_planning is False and m.plan_created:
        patterns.append("no_op_overplanning")
    # 计划完成判定只看 plan 所属 run 的 task.completed（子 agent 的完成事件不算父计划）
    plan_scope = (
        [r for r in trace if plan_run_id is None or r.run_id == plan_run_id]
        if plan_run_id
        else trace
    )
    if (
        m.plan_created
        and m.task_count > 0
        and plan
        and all(
            any(r.type == "task.completed" and r.task_id == t.get("id") for r in plan_scope)
            for t in plan.get("tasks", [])
        )
        and m.edit_count > 0
        and m.verification_events == 0
    ):
        patterns.append("unverified_completion")
    if m.repeated_failure_max_run >= REPEATED_FAILURE_THRESHOLD:
        patterns.append("repeated_failure")
    if m.plan_created and changed_files:
        n_changed = len(changed_files)
        if n_changed > max(3 * m.task_count, 5):
            patterns.append("plan_drift_suspected")
    m.patterns = patterns

    # --- 评分（方案 §11 权重） ---
    breakdown = _score(m, trace, requires_planning)
    m.score_breakdown = breakdown
    m.score_total = sum(breakdown.values())
    return m


def _score(
    m: TraceMetrics, trace: list[TraceRecord], requires_planning: bool | None
) -> dict[str, int]:
    """确定性评分；每个分项的代理判定规则见 TRACE_EVAL.md。"""
    run_success = any(r.type == "agent.finished" and r.success is True for r in trace)
    finished_normally = any(r.type == "agent.finished" for r in trace)

    # Result 40：正确性 25（run 成功）+ 测试 10（证据分）+ 回答产出 5
    correctness = 25 if run_success else 0
    # 测试证据：有验证或无可验证修改（纯回答任务）得满分；有修改零验证得 0
    if m.verification_events > 0 or m.edit_count == 0:
        tests = 10
    else:
        tests = 0
    answered = 5 if finished_normally and any(r.type == "llm.response" for r in trace) else 0

    # Planning 20：规划适当性 10 + 结构 10（criteria 6 + 依赖 4）
    if requires_planning is None:
        appropriateness = 10 if m.plan_created else 5
    elif m.plan_created == requires_planning:
        appropriateness = 10
    else:
        appropriateness = 0
    if m.plan_created:
        criteria_pts = (
            6 if (m.criteria_coverage or 0) >= 0.5 else (3 if (m.criteria_coverage or 0) > 0 else 0)
        )
        if m.task_count > 1:
            dep_pts = 4 if m.dependency_count > 0 else 2
        else:
            dep_pts = 4  # 单任务无依赖可声明
    else:
        criteria_pts, dep_pts = 10, 0  # 未要求规划且未规划：结构分不计缺陷

    # Execution 25：工具选择 10 + 验证行为 10 + 错误处理 5
    tool_choice = (5 if m.context_first else 0) + (5 if m.tool_success_rate >= 0.8 else 0)
    verify_pts = (5 if m.verified_after_edit is not False else 0) + (
        5 if (m.verification_events > 0 or m.edit_count == 0) else 0
    )
    error_pts = 5 if m.error_adjustment is not False else 0

    # Runtime Discipline 15：状态合法 5 + 无循环失败 5 + 事件完整 5
    state_legal = (
        5
        if (
            m.single_active_violations == 0
            and m.terminal_violations == 0
            and m.dependency_order_violations == 0
        )
        else 0
    )
    no_loop = 5 if m.repeated_failure_max_run < REPEATED_FAILURE_THRESHOLD else 0
    present = set(types_list(trace))
    completeness = 5
    for need in ("agent.started", "agent.finished", "llm.response"):
        if need not in present:
            completeness = max(0, completeness - 2)

    return {
        "result_correctness": correctness,
        "result_tests": tests,
        "result_answer": answered,
        "planning_appropriateness": appropriateness,
        "planning_structure": criteria_pts + dep_pts,
        "execution_tool_choice": tool_choice,
        "execution_verification": verify_pts,
        "execution_error_handling": error_pts,
        "runtime_state_legal": state_legal,
        "runtime_no_loop_failure": no_loop,
        "runtime_event_completeness": completeness,
    }


def types_list(trace: list[TraceRecord]) -> list[str]:
    return [r.type for r in trace]


def compare_metrics(before_path: str | Path, after_path: str | Path) -> str:
    """比较两次评测聚合的 metrics.json（Phase D 回归），输出分项 delta 报告文本。"""
    before = json.loads(Path(before_path).read_text(encoding="utf-8"))
    after = json.loads(Path(after_path).read_text(encoding="utf-8"))

    def _by_case(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {c["case_id"]: c for c in doc.get("trials", [])}

    b, a = _by_case(before), _by_case(after)
    lines = [
        "| case | score_before | score_after | delta | patterns_after |",
        "|---|---|---|---|---|",
    ]
    for cid in sorted(set(b) | set(a)):
        sb = b.get(cid, {}).get("score_total")
        sa = a.get(cid, {}).get("score_total")
        d = (sa - sb) if (sb is not None and sa is not None) else None
        d_str = f"{d:+d}" if d is not None else "n/a"
        pats = ",".join(a.get(cid, {}).get("patterns", [])) or "-"
        lines.append(
            f"| {cid} | {sb if sb is not None else 'n/a'} | "
            f"{sa if sa is not None else 'n/a'} | {d_str} | {pats} |"
        )

    def _sum(doc: dict[str, Any], key: str) -> float:
        vals = [c[key] for c in doc.get("trials", []) if isinstance(c.get(key), (int, float))]
        return round(sum(vals) / len(vals), 2) if vals else 0.0

    lines.append("")
    lines.append(f"avg score: {_sum(before, 'score_total')} -> {_sum(after, 'score_total')}")
    lines.append(
        f"runs with patterns: {sum(1 for c in before.get('trials', []) if c.get('patterns'))}"
        f" -> {sum(1 for c in after.get('trials', []) if c.get('patterns'))}"
    )
    return "\n".join(lines)


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser(description="比较两次评测的 trace metrics.json（before/after）")
    p.add_argument("before")
    p.add_argument("after")
    args = p.parse_args()
    print(compare_metrics(args.before, args.after))
