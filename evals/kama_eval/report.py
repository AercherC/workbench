"""
评测报告渲染。

职责：把一组 CaseOutcome 渲染为 Markdown 报告。
架构位置：位于 Eval 报告层，由 CLI 落盘并打印。

结构约定（v1.2）：
- model_sanity suite 是"模型自身 sanity"，不进入 Harness 主 benchmark；
  其余 suite 一律计入主 benchmark（排除了 model_sanity 的差集口径），
  model_sanity 放文末独立小节并显式标注。
- 概览顶部给出按 suite 的 pass 汇总（行业命名：Suite Success Rate 的雏形）；
  Phase 13 的 diagnostic suite（diag_*）按能力维度拆分成独立 suite，
  因此每个 slice 的 Success Rate 直接由本表的按 suite 汇总给出，无需新增综合分数。
"""

from __future__ import annotations

from evals.kama_eval.metrics import INFRA_STATUS
from evals.kama_eval.schema import CaseOutcome

# v1.2：主 benchmark = 除 model_sanity 外的全部 suite。
# 原实现把 suite 白名单写死为 ("smoke","regression","capability")，导致 Phase 13 新增的
# diagnostic suite 即使跑完也不会出现在报告里；改为排除式口径后，新增 suite 自动纳入。
EXCLUDED_SUITES = ("model_sanity",)
MODEL_SANITY_SUITE = "model_sanity"


def _rel(v: bool | None) -> str:
    if v is None:
        return "n/a"
    return "yes" if v else "no"


def _suite_rates(cases: list[CaseOutcome]) -> dict[str, tuple[int, int]]:
    """按 suite 统计 (passed_trials, total_trials)。

    外部依赖故障（infra_error）的 trial 从分母剔除：它不代表 Agent 能力失败，
    不应拉低 Suite Success Rate。
    """
    rates: dict[str, list[int]] = {}
    for o in cases:
        entry = rates.setdefault(o.suite, [0, 0])
        evaluable = [t for t in o.trials if t.status != INFRA_STATUS]
        entry[1] += len(evaluable)
        entry[0] += sum(1 for t in evaluable if t.status == "pass")
    return {k: (v[0], v[1]) for k, v in rates.items()}


def _summary_table(cases: list[CaseOutcome]) -> list[str]:
    lines = [
        "| case | suite | pass_rate | trials | reliable | progress | tok/succ | steps/succ | "
        "recovery | safety | false_success |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for o in cases:
        fs = sum(1 for t in o.trials if t.false_success)
        lines.append(
            f"| {o.case_id} | {o.suite} | {o.pass_rate:.0%} | "
            f"{len(o.trials)} | {_rel(o.reliable_success)}"
            f" | {_pct(o.progress_rate)} | {_num(o.tokens_per_success)} | "
            f"{_num(o.steps_per_success)}"
            f" | {_pct(o.recovery_success_rate)} | {o.safety_violation_count} | {fs} |"
        )
    return lines


def _pct(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.0%}"


def _num(v: float | int | None) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:.0f}" if v == int(v) else f"{v:.1f}"
    return str(v)


def _slice_table(cases: list[CaseOutcome]) -> list[str]:
    """按 suite 汇总的能力矩阵（section 7/8）：避免单一 KamaScore，分维度展示。"""
    buckets: dict[str, list[CaseOutcome]] = {}
    for o in cases:
        buckets.setdefault(o.suite, []).append(o)
    lines = [
        "| slice | cases | Success | Reliable | Progress | Tokens/Success | Recovery | Safety |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for suite in sorted(buckets):
        items = buckets[suite]
        passed = sum(1 for o in items if o.reliable_success is True)
        fails = sum(1 for o in items if o.reliable_success is False)
        unknown = sum(1 for o in items if o.reliable_success is None)
        reliable = (
            "yes"
            if (fails == 0 and unknown == 0 and passed == len(items))
            else f"{passed}/{len(items)}"
        )
        success = sum(o.pass_rate for o in items) / len(items)
        progress = _avg([o.progress_rate for o in items])
        tok = _avg([o.tokens_per_success for o in items])
        recovery = _avg([o.recovery_success_rate for o in items])
        safety = sum(o.safety_violation_count for o in items)
        lines.append(
            f"| {suite} | {len(items)} | {success:.0%} | {reliable}"
            f" | {_pct(progress)} | {_num(tok)} | {_pct(recovery)} | {safety} |"
        )
    return lines


def _avg(values: list[float | None]) -> float | None:
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return round(sum(vals) / len(vals), 2)


def _detail_sections(cases: list[CaseOutcome]) -> list[str]:
    lines: list[str] = []
    for o in cases:
        lines.append("")
        lines.append(f"## {o.case_id} ({o.suite})")
        for t in o.trials:
            prog = (
                f" progress={t.metrics.get('progress_completed')}/{t.metrics.get('progress_total')}"
                if t.metrics.get("progress_total") is not None
                else ""
            )
            lines.append(
                f"- repeat {t.repeat_index}: status={t.status} agent={t.agent_status} "
                f"false_success={t.false_success} metrics={t.metrics}{prog}"
            )
            for g in t.graders:
                mark = "✓" if g.passed else "✗"
                kind = "required" if g.required else "optional"
                lines.append(f"    - [{mark}] {g.grader_type} ({kind}/{g.category}): {g.message}")
            for m in t.milestones:
                mark = "✓" if m.passed else "✗"
                lines.append(f"    - [milestone {mark}] {m.id} ({m.grader_type}): {m.message}")
    return lines


def render_report(outcomes: list[CaseOutcome]) -> str:
    main = [o for o in outcomes if o.suite not in EXCLUDED_SUITES]
    sanity = [o for o in outcomes if o.suite == MODEL_SANITY_SUITE]

    reliable_pass = sum(1 for o in main if o.reliable_success is True)
    reliable_fail = sum(1 for o in main if o.reliable_success is False)
    unknown = sum(1 for o in main if o.reliable_success is None)
    false_success = sum(1 for o in main for t in o.trials if t.false_success)
    suite_rates = _suite_rates(main)

    lines = [
        "# KamaEval 报告",
        "",
        f"- 用例数(主 benchmark): {len(main)}"
        + (f" / model_sanity: {len(sanity)}" if sanity else ""),
        f"- 可靠通过: {reliable_pass} / 可靠失败: {reliable_fail} / 样本不足: {unknown}",
        f"- false_success 次数: {false_success}",
        "",
        "- Suite Success（pass trials / total trials）: "
        + ", ".join(
            f"{suite} {passed}/{total} ({passed / total:.0%})" if total else f"{suite} -"
            for suite, (passed, total) in suite_rates.items()
        ),
        "",
    ]

    if main:
        lines.append("### Harness 主 Benchmark")
        lines.extend(_summary_table(main))
        lines.extend(_detail_sections(main))

    if sanity:
        lines.append("")
        lines.append("### model_sanity（模型自身 sanity，不计入 Harness 主 Benchmark）")
        lines.extend(_summary_table(sanity))
        lines.extend(_detail_sections(sanity))

    # 14A 能力矩阵：分维度展示，替代单一 KamaScore（section 7/8）
    lines.append("")
    lines.append("### Slice Comparison（能力矩阵，分维度）")
    lines.extend(_slice_table(main + sanity))

    return "\n".join(lines)
