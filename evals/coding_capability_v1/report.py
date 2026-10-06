"""Phase 7A 主指标聚合与机器可读报告。"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence

from evals.coding_capability_v1.schema import AggregateResult, CapabilityTrialResult


def aggregate_trials(trials: list[CapabilityTrialResult]) -> AggregateResult:
    """计算能力指标，并显式保留 SCORED/LAUNCHED 与 FULL/SCORED 双分母。"""
    # 评分结果存在且明确标记 SCORED 才进入能力指标，避免未知执行被误计入分母。
    evaluable = [
        trial
        for trial in trials
        if trial.classification not in {"INFRA_ABORT", "EVALUATION_LIMIT"}
        and trial.score_status == "SCORED"
    ]
    total = len(evaluable)

    def rate(count: int) -> float:
        return round(count / total, 4) if total else 0.0

    execution_completion_rate = round(total / len(trials), 4) if trials else 0.0

    full = sum(trial.classification == "FULL" for trial in evaluable)
    target = sum(bool(trial.grader and trial.grader.target.passed) for trial in evaluable)
    regression = sum(bool(trial.grader and trial.grader.regression.passed) for trial in evaluable)
    hidden = sum(bool(trial.grader and trial.grader.hidden.passed) for trial in evaluable)
    workspace = sum(bool(trial.grader and trial.grader.workspace_valid) for trial in evaluable)
    taxonomy = Counter(trial.failure_type for trial in trials if trial.failure_type is not None)
    return AggregateResult(
        trial_count=len(trials),
        launched_trials=len(trials),
        scored_trials=total,
        not_scored_trials=len(trials) - total,
        execution_completion_rate=execution_completion_rate,
        capability_success_rate=rate(full),
        evaluable_trials=total,
        full_success_rate=rate(full),
        fail_to_pass_rate=rate(target),
        pass_to_pass_rate=rate(regression),
        hidden_pass_rate=rate(hidden),
        workspace_valid_rate=rate(workspace),
        agent_failures=total - full,
        infra_aborts=sum(trial.classification == "INFRA_ABORT" for trial in trials),
        evaluation_limits=sum(
            trial.classification == "EVALUATION_LIMIT" for trial in trials
        ),
        failure_taxonomy=dict(sorted(taxonomy.items())),
    )


def render_markdown_report(
    trials: list[CapabilityTrialResult],
    attributions: Sequence[Mapping[str, object]] | None = None,
) -> str:
    """生成与 summary.json 同源的人类可读基线报告。"""
    summary = aggregate_trials(trials)
    lines = [
        "# Coding Capability V1 Report",
        "",
        "## Aggregate metrics",
        "",
        f"- Trials: {summary.trial_count}",
        f"- LAUNCHED: {summary.launched_trials}",
        f"- SCORED: {summary.scored_trials}",
        f"- NOT_SCORED: {summary.not_scored_trials}",
        f"- Evaluable trials: {summary.evaluable_trials}",
        f"- Infrastructure aborts: {summary.infra_aborts}",
        f"- Evaluation limits: {summary.evaluation_limits}",
        f"- EXECUTION_COMPLETION_RATE (SCORED/LAUNCHED): {summary.execution_completion_rate:.4f}",
        f"- CAPABILITY_SUCCESS_RATE (FULL/SCORED): {summary.capability_success_rate:.4f}",
        f"- FULL_SUCCESS_RATE: {summary.full_success_rate:.4f}",
        f"- FAIL_TO_PASS: {summary.fail_to_pass_rate:.4f}",
        f"- PASS_TO_PASS: {summary.pass_to_pass_rate:.4f}",
        f"- HIDDEN: {summary.hidden_pass_rate:.4f}",
        f"- WORKSPACE_VALID: {summary.workspace_valid_rate:.4f}",
        "",
        "## Trial results",
        "",
        "| Case | Trial | Result | Target | Regression | "
        "Hidden | Workspace | Final changed files | Failure type |",
        "|---|---:|---|---:|---:|---:|---:|---:|---|",
    ]
    for trial in trials:
        grader = trial.grader
        lines.append(
            "| "
            + " | ".join(
                [
                    trial.case_id,
                    trial.trial_id,
                    trial.classification,
                    _pass_label(grader.target.passed if grader else None),
                    _pass_label(grader.regression.passed if grader else None),
                    _pass_label(grader.hidden.passed if grader else None),
                    _pass_label(grader.workspace_valid if grader else None),
                    _workspace_change_label(trial.metrics),
                    trial.failure_type or "-",
                ]
            )
            + " |"
        )
    lines.extend(
        [
            "",
            "Final changed files counts the filtered final workspace diff; `legacy: N` preserves "
            "the older trace-only Bash count.",
            "",
            "## Failure taxonomy",
            "",
        ]
    )
    if summary.failure_taxonomy:
        lines.extend(f"- {name}: {count}" for name, count in summary.failure_taxonomy.items())
    else:
        lines.append("- None")
    attribution_by_trial = {
        (str(item.get("case_id")), str(item.get("trial_id"))): item
        for item in (attributions or [])
    }
    lines.extend(
        [
            "",
            "## Execution attribution",
            "",
            "| Case | Trial | Score | Execution | Duration | Last active phase | "
            "Last activity | Agent step | Tool | Root cause |",
            "|---|---:|---|---|---:|---|---|---:|---|---|",
        ]
    )
    for trial in trials:
        item = attribution_by_trial.get((trial.case_id, trial.trial_id), {})
        last_activity = item.get("last_activity")
        duration = item.get("wall_duration")
        duration_text = f"{duration:.3f}" if isinstance(duration, (int, float)) else "-"
        lines.append(
            "| "
            + " | ".join(
                [
                    trial.case_id,
                    trial.trial_id,
                    str(item.get("score_status", trial.score_status)),
                    str(item.get("execution_outcome", trial.execution_outcome)),
                    duration_text,
                    str(item.get("last_active_phase") or "-"),
                    _report_cell(
                        json.dumps(last_activity, ensure_ascii=False, sort_keys=True)
                        if isinstance(last_activity, Mapping)
                        else "-"
                    ),
                    str(item.get("agent_step") or "-"),
                    str(item.get("tool_name") or "-"),
                    str(item.get("root_cause", trial.root_cause)),
                ]
            )
            + " |"
        )
    lines.extend(
        [
            "",
            "## Worker exit evidence",
            "",
            "| Case | Trial | Direct attribution | Termination | Exit code | Exception | "
            "stderr tail | run.finished | Checkpoint terminal | Result read |",
            "|---|---:|---|---|---:|---|---|---|---|---|",
        ]
    )
    for trial in trials:
        item = attribution_by_trial.get((trial.case_id, trial.trial_id), {})
        finished = item.get("run_finished_seen")
        checkpoint_status = item.get("checkpoint_terminal_status")
        checkpoint_finalized = item.get("checkpoint_terminal_finalized")
        checkpoint = (
            f"{checkpoint_status}/{str(checkpoint_finalized).lower()}"
            if checkpoint_status is not None or checkpoint_finalized is not None
            else "-"
        )
        result_read = item.get("evaluator_result_read")
        result_read_text = str(result_read).lower() if isinstance(result_read, bool) else "-"
        lines.append(
            "| "
            + " | ".join(
                [
                    trial.case_id,
                    trial.trial_id,
                    str(item.get("direct_attribution", "-")),
                    str(item.get("termination_reason", "-")),
                    str(item.get("worker_exit_code", "-")),
                    _report_cell(str(item.get("worker_exception_type", "-"))),
                    _report_cell(str(item.get("stderr_tail", "-"))),
                    str(finished).lower() if isinstance(finished, bool) else "-",
                    _report_cell(checkpoint),
                    result_read_text,
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def _pass_label(value: bool | None) -> str:
    """把三态 grader 值压缩为报告中的稳定短标签。"""
    if value is None:
        return "N/A"
    return "PASS" if value else "FAIL"


# 按当前或历史统计口径标明工作区文件计数的来源。
def _workspace_change_label(metrics: Mapping[str, object]) -> str:
    value = metrics.get("workspace_changed_file_count")
    if not isinstance(value, int) or isinstance(value, bool):
        return "N/A"
    if metrics.get("workspace_change_count_semantics") != "final_agent_workspace_diff_v1":
        return f"legacy: {value}"
    return str(value)


def _report_cell(value: str) -> str:
    """压缩 attribution JSON，避免安全活动字段破坏 Markdown 表格。"""
    return value.replace("|", "\\|").replace("\r", " ").replace("\n", " ")
