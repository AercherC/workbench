"""
Trace 采集与分析编排（双维度评测 Phase A+B 接线）。

职责：在 trial 落盘阶段把每次 run 的产物归集为方案 §4 的 eval_runs 布局，并触发
trace 分析器生成 metrics。必须在 environment.cleanup 之前调用（需要 workspace 与快照）。
架构位置：位于 Eval 执行支撑层，由 trial.run_trial 在 save_artifact 之后调用。

产物布局（<artifact_dir>/ 下）：
- result.json                      trial 级结果摘要（status/graders/metrics）
- runs/<run_id>/trace.jsonl        归一化 trace（统一 schema）
- runs/<run_id>/events.jsonl       原始事件副本（与 events/<run_id>.jsonl 等价，按布局约定落位）
- runs/<run_id>/plan.json          Planning State 副本（存在才写）
- runs/<run_id>/workspace_diff.patch  workspace 相对初始快照的统一 diff
- runs/<run_id>/metrics.json       该 run 的 trace 分析结果（指标 + 反模式 + 评分）
- trace_summary.json               trial 级汇总（跨 run 平均分与 pattern 并集）

requires_planning 推导（不改既有 case.yaml，避免 v1 冻结清单 hash 漂移）：
- suite 以 diag_planning / 标签含 planning → True（应规划）
- suite 为 simple → False（不应过度规划）
- 其余 → None（不判定规划适当性）
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from evals.kama_eval.schema import AgentRunArtifact, CaseOutcome, EvalCase, TrialResult
from evals.kama_eval.trace_analyzer import TraceMetrics, analyze_run
from evals.kama_eval.trace_schema import TraceRecord, build_trace_file
from evals.kama_eval.workspace_diff import compute_workspace_diff

_PLANNING_SUITES = ("diag_planning",)


def requires_planning(case: EvalCase) -> bool | None:
    """从 suite / tags 推导该用例是否「应规划」；None 表示不判定。"""
    if case.suite in _PLANNING_SUITES or "planning" in case.tags:
        return True
    if case.suite == "simple" or "no-planning" in case.tags:
        return False
    return None


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def capture_run_artifacts(
    artifact: AgentRunArtifact,
    artifact_dir: Path,
    env: Any,
    case: EvalCase,
    result: TrialResult,
) -> list[dict[str, Any]]:
    """归集双维度产物并逐 run 分析；返回 per-run 摘要（供 CLI 聚合）。

    事件/计划源文件位于 workspace 内（.eval_sessions/.../runs/<run_id>/），
    本函数在其被 cleanup 前完成复制与 diff。
    """
    artifact_dir.mkdir(parents=True, exist_ok=True)
    _write_json(
        artifact_dir / "result.json",
        {
            "case_id": result.case_id,
            "repeat_index": result.repeat_index,
            "status": result.status,
            "agent_status": result.agent_status,
            "agent_reason": result.agent_reason,
            "false_success": result.false_success,
            "metrics": result.metrics,
            "graders": [
                {
                    "grader_type": g.grader_type,
                    "passed": g.passed,
                    "required": g.required,
                    "category": g.category,
                    "message": g.message,
                }
                for g in result.graders
            ],
        },
    )

    snapshot: dict[str, str] = dict(getattr(env, "initial_snapshot", {}) or {})
    workspace = Path(artifact.workspace) if artifact.workspace else None
    patch: str = ""
    changed_files: list[str] = []
    if workspace is not None and workspace.is_dir():
        patch, diff_stat = compute_workspace_diff(snapshot, workspace)
        changed_files = sorted(set(diff_stat["changed"]) | set(diff_stat["added"]) | set(diff_stat["removed"]))

    want_planning = requires_planning(case)
    run_summaries: list[dict[str, Any]] = []

    for events_path, run_id in zip(artifact.events_paths, artifact.run_ids):
        run_dir = artifact_dir / "runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        records: list[TraceRecord] = build_trace_file(events_path, str(run_dir / "trace.jsonl"))
        src_events = Path(events_path)
        if src_events.is_file():
            shutil.copy2(src_events, run_dir / "events.jsonl")

        plan_path: Path | None = None
        candidate = src_events.parent / ".tasks" / "plan.json"
        if candidate.is_file():
            shutil.copy2(candidate, run_dir / "plan.json")
            plan_path = run_dir / "plan.json"
        plan = _load_plan(plan_path)

        if workspace is not None and workspace.is_dir():
            (run_dir / "workspace_diff.patch").write_text(patch, encoding="utf-8")

        analysis: TraceMetrics = analyze_run(
            records,
            plan,
            requires_planning=want_planning,
            changed_files=changed_files,
            plan_run_id=run_id if plan_path is not None else None,
        )
        _write_json(run_dir / "metrics.json", analysis.model_dump())

        run_summaries.append(
            {
                "run_id": run_id,
                "score_total": analysis.score_total,
                "patterns": analysis.patterns,
                "plan_created": analysis.plan_created,
                "task_count": analysis.task_count,
                "tool_calls": analysis.tool_calls,
                "tool_failed": analysis.tool_failed,
                "verification_events": analysis.verification_events,
                "state_violations": (
                    analysis.single_active_violations
                    + analysis.terminal_violations
                    + analysis.dependency_order_violations
                ),
                "artifacts": {
                    "trace": str(run_dir / "trace.jsonl"),
                    "events": str(run_dir / "events.jsonl"),
                    "plan": str(run_dir / "plan.json") if plan_path else None,
                    "diff": str(run_dir / "workspace_diff.patch") if patch else None,
                    "metrics": str(run_dir / "metrics.json"),
                },
            }
        )

    # payload trace（T3 评测基建）：worker 以 payload_trace=True 运行时归集 LLM 载荷轨迹，
    # 供聚合器统计 system-reminder 注入数（写后/A2/doom）；默认关闭不影响产物契约
    if artifact.payload_trace_path:
        src_trace = Path(artifact.payload_trace_path)
        if src_trace.is_file():
            shutil.copy2(src_trace, artifact_dir / "payload_trace.jsonl")

    # run 之外的 trace 事实兜底：无 events（infra_error）时也保留 diff 证据
    if not run_summaries and workspace is not None and workspace.is_dir() and patch:
        (artifact_dir / "workspace_diff.patch").write_text(patch, encoding="utf-8")

    scores = [s["score_total"] for s in run_summaries]
    patterns_union: list[str] = []
    for s in run_summaries:
        for p in s["patterns"]:
            if p not in patterns_union:
                patterns_union.append(p)
    summary = {
        "case_id": result.case_id,
        "repeat_index": result.repeat_index,
        "requires_planning": want_planning,
        "status": result.status,
        "score_avg": round(sum(scores) / len(scores), 1) if scores else None,
        "score_min": min(scores) if scores else None,
        "patterns": patterns_union,
        "state_violations_total": sum(s.get("state_violations", 0) for s in run_summaries),
        "runs": run_summaries,
    }
    _write_json(artifact_dir / "trace_summary.json", summary)
    return run_summaries


def _load_plan(plan_path: Path | None) -> dict[str, Any] | None:
    """读取 Planning State；缺失或损坏返回 None（分析器按无计划处理）。"""
    if plan_path is None:
        return None
    try:
        data = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


__all__ = ["capture_run_artifacts", "requires_planning", "write_trace_outputs"]


def write_trace_outputs(outcomes: list[CaseOutcome], output_dir: Path) -> str:
    """聚合各 trial 的 trace_summary.json，产出 <output_dir>/metrics.json 与 trace_report.md。

    - metrics.json：机器可读聚合（Phase D 回归对比 before/after 的输入格式）；
    - trace_report.md：人读的轨迹质量报告（评分 + 反模式）。
    返回报告文本供 CLI 打印。任何 trial 缺 trace_summary（如 infra_error）静默跳过。
    """
    from datetime import UTC, datetime

    trials_docs: list[dict[str, Any]] = []
    for outcome in outcomes:
        for t in outcome.trials:
            summary_path = Path(t.artifact_dir) / "trace_summary.json"
            if not summary_path.is_file():
                continue
            try:
                doc = json.loads(summary_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            doc["case_id"] = t.case_id
            doc["suite"] = outcome.suite
            doc["repeat_index"] = t.repeat_index
            doc["trial_status"] = t.status
            doc["false_success"] = t.false_success
            trials_docs.append(doc)

    scores = [d["score_avg"] for d in trials_docs if isinstance(d.get("score_avg"), (int, float))]
    pattern_counter: dict[str, int] = {}
    for d in trials_docs:
        for p in d.get("patterns", []):
            pattern_counter[p] = pattern_counter.get(p, 0) + 1
    planning_runs = sum(1 for d in trials_docs if d.get("requires_planning") is True)
    # plan_created 位于 trace_summary.json 的 runs[i] 内（run 级），trial 级需聚合
    planned_runs = sum(
        1
        for d in trials_docs
        if d.get("requires_planning") is True
        and any(r.get("plan_created") for r in d.get("runs", []))
    )
    state_violation_runs = sum(1 for d in trials_docs if d.get("state_violations_total", 0))

    summary = {
        "runs_analyzed": len(trials_docs),
        "score_avg": round(sum(scores) / len(scores), 1) if scores else None,
        "pattern_counts": pattern_counter,
        "planning_coverage": round(planned_runs / planning_runs, 2) if planning_runs else None,
        "state_violation_runs": state_violation_runs,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_json(
        output_dir / "metrics.json",
        {"generated_at": datetime.now(UTC).isoformat(), "summary": summary, "trials": trials_docs},
    )

    lines = [
        "## Trace Evaluation（执行轨迹维度）",
        "",
        f"- analyzed runs: {summary['runs_analyzed']}, avg score: {summary['score_avg']}",
        f"- planning coverage（应规划且已规划）: {summary['planning_coverage']}",
        f"- runs with state violations: {summary['state_violation_runs']}",
        f"- patterns: {pattern_counter or 'none'}",
        "",
        "| case | suite | status | score | patterns |",
        "|---|---|---|---|---|",
    ]
    for d in trials_docs:
        lines.append(
            f"| {d['case_id']} | {d['suite']} | {d['trial_status']} | {d.get('score_avg', 'n/a')} "
            f"| {','.join(d.get('patterns', [])) or '-'} |"
        )
    report = "\n".join(lines) + "\n"
    (output_dir / "trace_report.md").write_text(report, encoding="utf-8")
    return report
