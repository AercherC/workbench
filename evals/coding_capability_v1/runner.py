"""Phase 7A preflight、真实单 Agent trial、artifact 与 run manifest 编排。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Literal

from evals.coding_capability_v1.attribution import (
    aggregate_attribution,
    write_trial_attribution,
)
from evals.coding_capability_v1.behavior_diagnostics import _behavior_diagnostics
from evals.coding_capability_v1.grader import (
    classify_grader,
    grade_workspace,
    grader_has_infra_error,
    validate_case,
)
from evals.coding_capability_v1.loader import (
    LoadedCapabilityCase,
    case_hash,
)
from evals.coding_capability_v1.provenance import (
    evaluation_protocol_hash,
    runtime_baseline_hash,
)
from evals.coding_capability_v1.report import aggregate_trials, render_markdown_report
from evals.coding_capability_v1.run_manifest import (
    build_run_manifest,
    validate_resume_manifest,
)
from evals.coding_capability_v1.schema import CapabilityTrialResult, GraderResult, PreflightResult
from evals.kama_eval.agent.base import AgentAdapter
from evals.kama_eval.environment.local import LocalEnvironment
from evals.kama_eval.execution_diagnostics import (
    append_phase_record,
    archive_workspace_diagnostics,
    infer_execution_fact,
    summarize_diagnostics,
)
from evals.kama_eval.metrics import extract_metrics
from evals.kama_eval.recorder import save_artifact
from evals.kama_eval.schema import EvalCase, TrialLimits, TrialResult, TurnSpec
from evals.kama_eval.trace_eval import capture_run_artifacts
from evals.kama_eval.workspace_diff import compute_workspace_diff

FAILURE_TYPES = (
    "NAVIGATION_MISS",
    "MISDIAGNOSIS",
    "INCORRECT_PATCH",
    "REGRESSION",
    "NO_VERIFICATION",
    "PREMATURE_COMPLETION",
    "TOOL_FAILURE",
    "ENVIRONMENT_FAILURE",
    "CONTEXT_FAILURE",
    "BUDGET_EXHAUSTED",
    "UNKNOWN",
)


def _eval_case(loaded: LoadedCapabilityCase) -> EvalCase:
    """把 Phase 7A 小 schema 映射到既有真实 Agent adapter 接口。"""
    case = loaded.case
    return EvalCase(
        id=case.case_id,
        suite="coding_capability_v1",
        description=f"{case.category}: {case.difficulty}",
        turns=[TurnSpec(input=case.instruction)],
        fixture=case.workspace_fixture,
        limits=TrialLimits(
            max_steps=case.max_steps,
            timeout_seconds=case.timeout,
            provider_attempt_timeout_seconds=case.provider_attempt_timeout_seconds,
            provider_stream_idle_timeout_seconds=case.provider_stream_idle_timeout_seconds,
        ),
        tags=[case.category, *case.tags],
        version=case.version,
    )


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def _failure_type(
    classification: str,
    agent_reason: str | None,
    grader: Any,
    execution_outcome: str | None = None,
) -> str | None:
    """只分类确定性明显的失败；其余保留 UNKNOWN，避免启发式硬猜。"""
    if classification == "FULL":
        return None
    if classification == "INFRA_ABORT":
        # 只有安全诊断明确指向 provider 才归为环境失败；墙钟截止和未知保持 UNKNOWN。
        if execution_outcome in {
            "PROVIDER_ERROR",
            "PROVIDER_ATTEMPT_TIMEOUT",
            "PROVIDER_STREAM_IDLE_TIMEOUT",
        }:
            return "ENVIRONMENT_FAILURE"
        return "UNKNOWN"
    if classification == "EVALUATION_LIMIT":
        return "EVALUATION_LIMIT"
    if classification == "WORKSPACE_VIOLATION":
        return None
    if agent_reason == "exceeded_max_steps":
        return "BUDGET_EXHAUSTED"
    if grader is not None and not grader.regression.passed:
        return "REGRESSION"
    if grader is not None and not grader.target.passed:
        return "INCORRECT_PATCH"
    if grader is not None and not grader.hidden.passed:
        return "INCORRECT_PATCH"
    return "UNKNOWN"


# 在 workspace 清理前从 control_dir 收集失败 worker 的诊断与会话事件。
def _save_partial_worker_events(
    workspace: Path,
    artifact_dir: Path,
    error: object,
    *,
    control_dir: Path | None = None,
    session_root: Path | None = None,
) -> dict[str, str]:
    """清理前归档安全诊断；保留旧函数名以兼容既有 harness 调用。"""
    return archive_workspace_diagnostics(
        workspace,
        artifact_dir,
        error,
        control_dir=control_dir,
        session_root=session_root,
    )


async def run_trial(
    loaded: LoadedCapabilityCase,
    adapter: AgentAdapter,
    output_dir: Path,
    trial_index: int,
    *,
    evaluation_protocol_digest: str | None = None,
) -> CapabilityTrialResult:
    """从 fresh fixture 运行一次 Agent，再由外部 grader 判定并归档证据。"""
    case = loaded.case
    eval_case = _eval_case(loaded)
    environment = LocalEnvironment()
    env = await environment.prepare(eval_case, loaded.case_dir)
    trial_id = f"trial-{trial_index + 1}"
    artifact_dir = output_dir / case.case_id / trial_id
    protocol_digest = evaluation_protocol_digest or evaluation_protocol_hash()
    _write_json(
        artifact_dir / "trial_manifest.json",
        {
            "case_id": case.case_id,
            "trial_id": trial_id,
            "case_hash": case_hash(loaded),
            "evaluation_protocol_hash": protocol_digest,
            "runtime_baseline_hash": runtime_baseline_hash(),
            "max_steps": case.max_steps,
            "timeout": case.timeout,
            "provider_attempt_timeout_seconds": case.provider_attempt_timeout_seconds,
            "provider_stream_idle_timeout_seconds": case.provider_stream_idle_timeout_seconds,
            "model_budget_policy": getattr(adapter, "model_budget_policy", {}),
            "single_agent": True,
        },
    )
    artifact = None
    try:
        try:
            artifact = await adapter.run(eval_case, env)
        except Exception as exc:
            # worker 失败时先归档执行事实，再清理临时 workspace；异常原文不进入结果。
            execution_fact = _save_partial_worker_events(
                env.workspace,
                artifact_dir,
                exc,
                control_dir=env.control_dir,
                session_root=(env.control_dir / "sessions") if env.control_dir else None,
            )
            safe_reason = execution_fact["execution_outcome"].lower()
            result = CapabilityTrialResult(
                case_id=case.case_id,
                trial_id=trial_id,
                classification="INFRA_ABORT",
                agent_status="unknown",
                agent_reason=safe_reason,
                failure_type=_failure_type(
                    "INFRA_ABORT", safe_reason, None, execution_fact["execution_outcome"]
                ),
                artifact_dir=str(artifact_dir),
                execution_outcome=execution_fact["execution_outcome"],
                root_cause=execution_fact["root_cause"],
                execution_root_cause=execution_fact["root_cause"],
                score_status="NOT_SCORED",
                score_reason="EXECUTION_INCOMPLETE",
                diagnostics_path=str(artifact_dir / "execution_diagnostics.jsonl"),
            )
            # worker 截止时 workspace 仍在；先归档实际差异，再由 finally 清理临时目录。
            partial_patch, partial_changes = compute_workspace_diff(
                env.initial_snapshot,
                env.workspace,
            )
            patch_path = artifact_dir / "patch.diff"
            patch_path.write_text(partial_patch, encoding="utf-8")
            _write_json(
                artifact_dir / "partial_patch_manifest.json",
                {
                    "status": "UNSCORED_PARTIAL_PATCH",
                    "complete": False,
                    "reason": execution_fact["execution_outcome"],
                    "changed_files": partial_changes["changed"],
                    "added_files": partial_changes["added"],
                    "removed_files": partial_changes["removed"],
                    "patch_has_content": bool(partial_patch),
                },
            )
            result.patch_path = str(patch_path)
            _write_json(
                artifact_dir / "grader.json",
                {
                    "classification": "INFRA_ABORT",
                    "execution_outcome": execution_fact["execution_outcome"],
                    "root_cause": execution_fact["root_cause"],
                    "score_status": "NOT_SCORED",
                    "error_type": type(exc).__name__,
                },
            )
            _write_json(
                artifact_dir / "agent_result.json",
                {
                    "agent_status": "unknown",
                    "reason": safe_reason,
                    "run_ids": [],
                    "execution_outcome": execution_fact["execution_outcome"],
                    "execution_root_cause": execution_fact["root_cause"],
                },
            )
            _write_json(artifact_dir / "result.json", result.model_dump())
            return result

        patch, workspace_changes = compute_workspace_diff(env.initial_snapshot, env.workspace)
        diagnostics_source = (
            Path(artifact.execution_diagnostics_path)
            if artifact.execution_diagnostics_path is not None
            else artifact_dir / "execution_diagnostics.jsonl"
        )
        execution_fact = infer_execution_fact(
            agent_status=artifact.agent_status,
            agent_reason=artifact.reason,
            diagnostics=summarize_diagnostics(diagnostics_source),
        )
        evaluation_limit = execution_fact["execution_outcome"] in {
            "MODEL_CALL_LIMIT",
            "TOKEN_LIMIT",
            "TOKEN_USAGE_UNAVAILABLE",
        }
        grader: GraderResult | None = None
        grader_error: Exception | None = None
        if evaluation_limit:
            # 额度边界是预先定义的执行删失，不运行 grader，也不进入能力分母。
            now = time.monotonic()
            append_phase_record(
                diagnostics_source,
                phase="grader",
                outcome="SKIPPED_EVALUATION_LIMIT",
                started=now,
                ended=now,
                clock_domain="parent",
                extra={"score_status": "NOT_SCORED"},
            )
        else:
            grader_started = time.monotonic()
            try:
                grader = grade_workspace(loaded, env.workspace, env.initial_snapshot)
            except Exception as exc:
                grader = None
                grader_error = exc
            grader_ended = time.monotonic()
            if grader_error is not None:
                append_phase_record(
                    diagnostics_source,
                    phase="grader",
                    outcome="GRADER_ERROR",
                    started=grader_started,
                    ended=grader_ended,
                    clock_domain="parent",
                    extra={"error_type": type(grader_error).__name__},
                )
            else:
                assert grader is not None
                append_phase_record(
                    diagnostics_source,
                    phase="grader",
                    outcome=("GRADER_ERROR" if grader_has_infra_error(grader) else "SCORED"),
                    started=grader_started,
                    ended=grader_ended,
                    clock_domain="parent",
                    extra={
                        "score_status": (
                            "NOT_SCORED" if grader_has_infra_error(grader) else "SCORED"
                        )
                    },
                )
        execution_incomplete = execution_fact["execution_outcome"] in {
            "UNKNOWN",
            "TRIAL_WALL_TIMEOUT",
            "WORKER_ERROR",
            "HARNESS_ERROR",
            "PROVIDER_ERROR",
            "PROVIDER_ATTEMPT_TIMEOUT",
            "PROVIDER_STREAM_IDLE_TIMEOUT",
            "MODEL_CALL_LIMIT",
            "TOKEN_LIMIT",
            "TOKEN_USAGE_UNAVAILABLE",
        }
        # Provider/transport 或未归因异常属于执行中断，不能被空 workspace 误算成 Agent failure。
        grader_infra = grader is not None and grader_has_infra_error(grader)
        classification: Literal[
            "FULL", "PARTIAL", "FAIL", "INFRA_ABORT", "EVALUATION_LIMIT", "WORKSPACE_VIOLATION"
        ]
        if evaluation_limit:
            classification = "EVALUATION_LIMIT"
        elif grader_error is not None or grader_infra or execution_incomplete:
            classification = "INFRA_ABORT"
        else:
            assert grader is not None
            classification = classify_grader(grader)
        score_status: Literal["SCORED", "NOT_SCORED"] = (
            "NOT_SCORED" if classification in {"INFRA_ABORT", "EVALUATION_LIMIT"} else "SCORED"
        )
        score_reason = (
            execution_fact["execution_outcome"]
            if evaluation_limit
            else "GRADER_ERROR"
            if grader_error is not None or grader_infra
            else "EXECUTION_INCOMPLETE"
            if execution_incomplete
            else None
        )
        metrics = extract_metrics(artifact)
        result = CapabilityTrialResult(
            case_id=case.case_id,
            trial_id=trial_id,
            classification=classification,
            agent_status=artifact.agent_status,
            agent_reason=artifact.reason,
            failure_type=_failure_type(
                classification,
                artifact.reason,
                grader,
                execution_fact["execution_outcome"],
            ),
            grader=grader,
            metrics=metrics,
            final_message=artifact.outputs[-1] if artifact.outputs else "",
            artifact_dir=str(artifact_dir),
            patch_path=str(artifact_dir / "patch.diff"),
            trajectory_paths=[
                str(artifact_dir / "runs" / run_id / "trace.jsonl") for run_id in artifact.run_ids
            ],
            execution_outcome=execution_fact["execution_outcome"],
            root_cause=execution_fact["root_cause"],
            execution_root_cause=execution_fact["root_cause"],
            score_status=score_status,
            score_reason=score_reason,
            diagnostics_path=str(artifact_dir / "execution_diagnostics.jsonl"),
        )
        save_artifact(artifact, artifact_dir)
        compatibility_result = TrialResult(
            case_id=case.case_id,
            repeat_index=trial_index,
            status=(
                "infra_error"
                if classification in {"INFRA_ABORT", "EVALUATION_LIMIT"}
                else "pass"
                if classification == "FULL"
                else "fail"
            ),
            agent_status=artifact.agent_status,
            agent_reason=artifact.reason,
            false_success=artifact.agent_status == "success" and classification != "FULL",
            metrics=metrics,
            artifact_dir=str(artifact_dir),
        )
        capture_run_artifacts(artifact, artifact_dir, env, eval_case, compatibility_result)
        trace_paths = [
            artifact_dir / "runs" / run_id / "trace.jsonl" for run_id in artifact.run_ids
        ]
        result.metrics = _behavior_diagnostics(trace_paths, metrics, workspace_changes)
        (artifact_dir / "patch.diff").write_text(patch, encoding="utf-8")
        _write_json(
            artifact_dir / "grader.json",
            grader.model_dump()
            if grader is not None
            else {
                "classification": classification,
                "score_status": "NOT_SCORED",
                "execution_outcome": execution_fact["execution_outcome"],
                "error_type": type(grader_error).__name__ if grader_error else "unknown",
            },
        )
        _write_json(artifact_dir / "result.json", result.model_dump())
        return result
    finally:
        try:
            await environment.cleanup(env)
        except Exception as exc:
            # 已落盘的评分仍是本次尝试的事实；清理错误独立留痕。
            _write_json(
                artifact_dir / "cleanup_error.json",
                {
                    "event": "environment.cleanup_failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                },
            )


async def run_benchmark(
    cases: list[LoadedCapabilityCase],
    adapter: AgentAdapter,
    output_dir: Path,
    *,
    representative_cases: set[str] | None = None,
    resume_from: Path | None = None,
) -> tuple[list[PreflightResult], list[CapabilityTrialResult]]:
    """先完成 preflight；显式续跑时复用已有结果并保留每次尝试的来源。"""
    if output_dir.exists() and any(output_dir.iterdir()):
        raise RuntimeError(f"output directory is not empty: {output_dir}")
    representative = representative_cases or set()
    preflight = [validate_case(loaded) for loaded in cases]
    _write_json(output_dir / "preflight.json", [item.model_dump() for item in preflight])
    invalid = [item.case_id for item in preflight if not item.valid]
    if invalid:
        raise RuntimeError(f"INFRA_ABORT invalid capability cases: {', '.join(invalid)}")

    counts = {
        loaded.case.case_id: 3 if loaded.case.case_id in representative else 1 for loaded in cases
    }
    timeout_policy = getattr(
        adapter,
        "timeout_policy",
        {
            "provider_attempt_timeout_seconds": None,
            "provider_stream_idle_timeout_seconds": None,
        },
    )
    model_budget_policy = getattr(
        adapter,
        "model_budget_policy",
        {"max_model_responses": None, "max_tokens_including_cache": None},
    )
    manifest = build_run_manifest(
        cases,
        run_id=output_dir.name,
        trial_counts=counts,
        timeout_policy=timeout_policy,
        model_budget_policy=model_budget_policy,
    )
    evaluation_protocol_digest = manifest["evaluation_protocol_hash"]
    if resume_from is not None:
        source_manifest = json.loads(
            (resume_from / "run_manifest.json").read_text(encoding="utf-8")
        )
        validate_resume_manifest(source_manifest, manifest)
        manifest["resume_from"] = str(resume_from.resolve())
    _write_json(output_dir / "run_manifest.json", manifest)
    trials: list[CapabilityTrialResult] = []
    sources: list[dict[str, str]] = []
    for loaded in cases:
        for index in range(counts[loaded.case.case_id]):
            prior_path = (
                resume_from / loaded.case.case_id / f"trial-{index + 1}" / "result.json"
                if resume_from is not None
                else None
            )
            if prior_path is not None and prior_path.is_file():
                try:
                    prior_payload = json.loads(prior_path.read_text(encoding="utf-8"))
                    reusable = (
                        isinstance(prior_payload, dict)
                        and prior_payload.get("case_id") == loaded.case.case_id
                        and prior_payload.get("trial_id") == f"trial-{index + 1}"
                        and prior_payload.get("classification") != "INFRA_ABORT"
                        and prior_payload.get("score_status", "SCORED") == "SCORED"
                        and prior_payload.get("grader") is not None
                        and (
                            prior_payload.get("execution_outcome") in {"COMPLETED", "TASK_LIMIT"}
                            or prior_payload.get("execution_outcome") in {None, "UNKNOWN"}
                        )
                    )
                    trial = (
                        CapabilityTrialResult.model_validate(prior_payload) if reusable else None
                    )
                except (OSError, json.JSONDecodeError, ValueError):
                    trial = None
                if trial is not None:
                    origin = "reused"
                    source = prior_path
                else:
                    trial = await run_trial(
                        loaded,
                        adapter,
                        output_dir,
                        index,
                        evaluation_protocol_digest=evaluation_protocol_digest,
                    )
                    origin = "new"
                    source = output_dir / loaded.case.case_id / f"trial-{index + 1}" / "result.json"
            else:
                trial = await run_trial(
                    loaded,
                    adapter,
                    output_dir,
                    index,
                    evaluation_protocol_digest=evaluation_protocol_digest,
                )
                origin = "new"
                source = output_dir / loaded.case.case_id / f"trial-{index + 1}" / "result.json"
            trials.append(trial)
            sources.append(
                {
                    "case_id": loaded.case.case_id,
                    "trial_id": trial.trial_id,
                    "origin": origin,
                    "result_path": str(source.resolve()),
                    "evaluation_protocol_hash": evaluation_protocol_digest,
                }
            )
    attributions: list[dict[str, Any]] = []
    for trial in trials:
        attribution_dir = output_dir / trial.case_id / trial.trial_id
        if not attribution_dir.is_dir():
            # 复用旧 scored trial 时只在新批次写 summary，不能改写来源 artifact。
            attribution_dir.mkdir(parents=True, exist_ok=True)
        attributions.append(write_trial_attribution(attribution_dir, trial.model_dump()))
    attribution_summary = aggregate_attribution(attributions)
    _write_json(output_dir / "attribution_summary.json", attribution_summary)
    _write_json(output_dir / "trial_sources.json", sources)
    _write_json(output_dir / "trials.json", [trial.model_dump() for trial in trials])
    _write_json(output_dir / "summary.json", aggregate_trials(trials).model_dump())
    (output_dir / "report.md").write_text(
        render_markdown_report(trials, attributions), encoding="utf-8"
    )
    return preflight, trials
