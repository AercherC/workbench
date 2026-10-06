"""基于既有产物的 execution attribution 纯后处理。

本模块不启动 Agent、不调用 grader，也不改变 reward。它只读取
``result.json``、``execution_diagnostics.jsonl``（旧产物兼容
``partial_events.jsonl``）和 ``worker_exit.json``，把执行可靠性与能力评分
分别汇总；wall timeout 的 active phase 只作为截止时的证据，不升级为根因。
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from evals.kama_eval.execution_diagnostics import (
    load_diagnostic_records,
    safe_event_record,
    summarize_diagnostics,
)

_EXECUTION_OUTCOMES = (
    "COMPLETED",
    "TASK_LIMIT",
    "TRIAL_WALL_TIMEOUT",
    "PROVIDER_ERROR",
    "PROVIDER_ATTEMPT_TIMEOUT",
    "PROVIDER_STREAM_IDLE_TIMEOUT",
    "MODEL_CALL_LIMIT",
    "TOKEN_LIMIT",
    "TOKEN_USAGE_UNAVAILABLE",
    "TOOL_TIMEOUT",
    "WORKER_ERROR",
    "HARNESS_ERROR",
    "UNKNOWN",
)
_WALL_TIMEOUT_ATTRIBUTIONS = (
    "provider-active",
    "tool-active",
    "agent-step-active",
    "worker/unknown",
)


_DIRECT_ATTRIBUTIONS = (
    "not_applicable",
    "worker_wrapper_failure_after_terminal",
    "worker_wrapper_failure_before_terminal",
    "process_abnormal_exit_after_terminal",
    "process_abnormal_exit_unknown",
    "evaluator_worker_spawn_failure",
    "evaluator_result_collection_failure",
    "wall_timeout_process_termination",
)


def _read_json_object(path: Path) -> dict[str, Any]:
    """读取一个可选 JSON 对象；坏产物只使 attribution 保守退化。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _phase_for_event(event_type: str) -> str:
    """把旧 partial event 的类型映射为诊断阶段。"""
    if event_type.startswith("tool.call_"):
        return "tool"
    if event_type.startswith("llm."):
        return "provider"
    if event_type.startswith("step."):
        return "agent_step"
    return "agent"


def _legacy_partial_summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    """兼容 Phase 7B-R1 的 raw partial_events，不重建不存在的根因事实。"""
    active: dict[str, dict[str, Any]] = {}
    last_activity: dict[str, Any] | None = None
    counter = 0
    for raw in records:
        event_type = str(raw.get("type", "unknown"))
        safe = safe_event_record(raw)
        phase = _phase_for_event(event_type)
        run_id = raw.get("run_id") if isinstance(raw.get("run_id"), str) else None
        step = raw.get("step") if isinstance(raw.get("step"), int) else None
        tool_use_id = raw.get("tool_use_id") if isinstance(raw.get("tool_use_id"), str) else None
        if event_type == "run.started" and run_id is not None:
            active[f"agent:{run_id}"] = {"phase": "agent", "phase_id": f"agent:{run_id}"}
        elif event_type == "step.started" and run_id is not None and step is not None:
            active[f"step:{run_id}:{step}"] = {
                "phase": "agent_step",
                "phase_id": f"step:{run_id}:{step}",
                "run_id": run_id,
                "step": step,
            }
            active[f"provider:{run_id}:{step}"] = {
                "phase": "provider",
                "phase_id": f"provider:{run_id}:{step}",
                "run_id": run_id,
                "step": step,
            }
        elif event_type == "llm.usage" and run_id is not None:
            for phase_id in list(active):
                if phase_id.startswith(f"provider:{run_id}:"):
                    active.pop(phase_id, None)
        elif event_type == "tool.call_started" and run_id is not None:
            phase_id = f"tool:{run_id}:{counter}"
            counter += 1
            active[tool_use_id or phase_id] = {
                "phase": "tool",
                "phase_id": phase_id,
                "run_id": run_id,
                **({"step": step} if step is not None else {}),
                **({"tool_name": safe["tool_name"]} if "tool_name" in safe else {}),
            }
        elif event_type in {"tool.call_finished", "tool.call_failed"}:
            if tool_use_id is not None:
                active.pop(tool_use_id, None)
            else:
                matching = [
                    key
                    for key, value in active.items()
                    if value.get("phase") == "tool"
                    and (run_id is None or value.get("run_id") == run_id)
                ]
                if matching:
                    active.pop(matching[-1], None)
        elif event_type == "step.finished" and run_id is not None and step is not None:
            active.pop(f"step:{run_id}:{step}", None)
        elif event_type == "run.finished" and run_id is not None:
            for phase_id in list(active):
                if active[phase_id].get("run_id") == run_id or phase_id == f"agent:{run_id}":
                    active.pop(phase_id, None)
        safe["phase"] = phase
        last_activity = safe
    active_values = list(active.values())
    return {
        "record_count": len(records),
        "last_activity": last_activity,
        "active_phases": active_values,
        "phase_outcomes": {},
        "provider_outcomes": [],
        "tool_outcomes": [],
        "provider_waiting": any(item.get("phase") == "provider" for item in active_values),
        "tool_waiting": any(item.get("phase") == "tool" for item in active_values),
    }


def _diagnostic_summary(path: Path | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """读取新版诊断，或把旧 raw event 转成同一组最小阶段事实。"""
    if path is None or not path.is_file():
        return ({}, [])
    records = load_diagnostic_records(path)
    if any(record.get("record_type") for record in records):
        return summarize_diagnostics(path), records
    return _legacy_partial_summary(records), records


def _diagnostic_path(artifact_dir: Path, result: Mapping[str, Any]) -> Path | None:
    """按新文件、兼容别名和 result 指针的顺序寻找诊断文件。"""
    candidates = [
        artifact_dir / "execution_diagnostics.jsonl",
        artifact_dir / "partial_events.jsonl",
    ]
    raw_path = result.get("diagnostics_path")
    if isinstance(raw_path, str) and raw_path:
        pointed = Path(raw_path)
        candidates.extend([artifact_dir / pointed, pointed])
    return next((path for path in candidates if path.is_file()), None)


def _normalise_last_activity(value: object) -> dict[str, Any] | None:
    """只保留安全的最后活动字段，并兼容旧事件的 ``type`` 命名。"""
    if not isinstance(value, Mapping):
        return None
    output: dict[str, Any] = {}
    event = value.get("event", value.get("type"))
    if isinstance(event, str):
        output["event"] = event
        output["phase"] = value.get("phase", _phase_for_event(event))
    elif isinstance(value.get("phase"), str):
        output["phase"] = value["phase"]
    for key in ("run_id", "step", "tool_name", "wall_ts", "monotonic"):
        item = value.get(key)
        if isinstance(item, (str, int, float)) and not isinstance(item, bool):
            output[key] = item
    return output or None


def _number(value: object) -> float | None:
    """把产物中的数值字段转成有限浮点数，拒绝布尔值。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _known_outcome(value: object) -> str | None:
    """校验 execution outcome，未知枚举值统一保守归入 UNKNOWN。"""
    return value if isinstance(value, str) and value in _EXECUTION_OUTCOMES else None


def _infer_outcome(result: Mapping[str, Any], worker_exit: Mapping[str, Any]) -> str:
    """按明确产物事实推导 outcome；active phase 不参与根因猜测。"""
    for value in (result.get("execution_outcome"), worker_exit.get("execution_outcome")):
        outcome = _known_outcome(value)
        if outcome is not None and outcome != "UNKNOWN":
            return outcome
    reason = result.get("agent_reason")
    if isinstance(reason, str):
        lowered = reason.lower()
        if "timeout after" in lowered or "wall_timeout" in lowered:
            return "TRIAL_WALL_TIMEOUT"
        if reason in {"llm_error", "provider_error"}:
            return "PROVIDER_ERROR"
        if reason in {"exceeded_max_steps", "max_steps_incomplete"}:
            return "TASK_LIMIT"
    exit_reason = str(worker_exit.get("exit_reason", "")).lower()
    if "timeout" in exit_reason or "deadline" in exit_reason:
        return "TRIAL_WALL_TIMEOUT"
    if exit_reason in {"worker_nonzero_exit", "worker_error"}:
        return "WORKER_ERROR"
    if exit_reason in {"worker_spawn_error", "harness_error"}:
        return "HARNESS_ERROR"
    classification = result.get("classification")
    if classification != "INFRA_ABORT" and result.get("grader") is not None:
        return "COMPLETED"
    return "UNKNOWN"


def _infer_score_status(result: Mapping[str, Any], outcome: str) -> str:
    """只把 grader 已完成且非基础设施中断的 trial 记为 SCORED。"""
    raw = result.get("score_status")
    if raw in {"SCORED", "NOT_SCORED"}:
        return str(raw)
    if result.get("classification") == "INFRA_ABORT" or result.get("grader") is None:
        return "NOT_SCORED"
    return "SCORED" if outcome in {"COMPLETED", "TASK_LIMIT"} else "NOT_SCORED"


def _infer_root_cause(
    result: Mapping[str, Any], worker_exit: Mapping[str, Any], outcome: str
) -> str:
    """只使用明确 error/exit 事实；wall timeout 永远保留 UNKNOWN。"""
    if outcome == "TRIAL_WALL_TIMEOUT":
        return "UNKNOWN"
    for value in (
        result.get("root_cause"),
        result.get("execution_root_cause"),
        worker_exit.get("root_cause"),
    ):
        if isinstance(value, str) and value not in {"", "UNKNOWN"}:
            return value
    if outcome in {"PROVIDER_ERROR", "PROVIDER_ATTEMPT_TIMEOUT", "PROVIDER_STREAM_IDLE_TIMEOUT"}:
        return "PROVIDER"
    if outcome == "TOOL_TIMEOUT":
        return "TOOL"
    if outcome in {"MODEL_CALL_LIMIT", "TOKEN_LIMIT", "TOKEN_USAGE_UNAVAILABLE"}:
        return "EVALUATION"
    if outcome == "TASK_LIMIT":
        return "AGENT"
    if outcome == "WORKER_ERROR":
        return "WORKER"
    if outcome == "HARNESS_ERROR":
        return "HARNESS"
    if outcome == "COMPLETED":
        return "NONE"
    return "UNKNOWN"


def _timeout_attribution(
    outcome: str,
    last_phase: str | None,
    active_phases: Sequence[Mapping[str, Any]],
    provider_waiting: bool,
    tool_waiting: bool,
) -> str:
    """返回 wall deadline 到达时的 phase evidence，而不是根因。"""
    if outcome != "TRIAL_WALL_TIMEOUT":
        return "worker/unknown"
    # 最后一个安全活动点比仍未闭合的旧阶段更直接；两者都只是截止时证据。
    if last_phase == "tool":
        return "tool-active"
    if last_phase == "provider":
        return "provider-active"
    if last_phase == "agent_step":
        return "agent-step-active"
    if tool_waiting:
        return "tool-active"
    if provider_waiting:
        return "provider-active"
    phases = {item.get("phase") for item in active_phases}
    if "tool" in phases:
        return "tool-active"
    if "provider" in phases:
        return "provider-active"
    if "agent_step" in phases:
        return "agent-step-active"
    return "worker/unknown"


# 根据退出链路事实标记直接归因，不把证据标签升级为底层根因。
def _direct_attribution(
    *,
    outcome: str,
    exit_reason: object,
    exception_type: object,
    run_finished_seen: bool,
    result_read: object,
) -> str:
    if outcome == "TRIAL_WALL_TIMEOUT":
        return "wall_timeout_process_termination"
    if outcome == "HARNESS_ERROR" and exit_reason == "worker_spawn_error":
        return "evaluator_worker_spawn_failure"
    if outcome == "HARNESS_ERROR" and exit_reason == "worker_result_read_error":
        return "evaluator_result_collection_failure"
    if outcome == "WORKER_ERROR":
        if isinstance(exception_type, str) and exception_type:
            return (
                "worker_wrapper_failure_after_terminal"
                if run_finished_seen
                else "worker_wrapper_failure_before_terminal"
            )
        return (
            "process_abnormal_exit_after_terminal"
            if run_finished_seen
            else "process_abnormal_exit_unknown"
        )
    if result_read is False and outcome == "HARNESS_ERROR":
        return "evaluator_result_collection_failure"
    return "not_applicable"


# 从 worker marker 与归档生命周期中提取稳定的退出证据字段。
def _worker_evidence(
    worker_exit: Mapping[str, Any],
    records: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    marker = worker_exit.get("worker_process")
    process = marker if isinstance(marker, Mapping) else worker_exit
    lifecycle = process.get("lifecycle")
    if not isinstance(lifecycle, Mapping):
        lifecycle = worker_exit.get("lifecycle")
    lifecycle = lifecycle if isinstance(lifecycle, Mapping) else {}
    finished = lifecycle.get("run_finished")
    finished = finished if isinstance(finished, list) else []
    checkpoints = lifecycle.get("checkpoints")
    checkpoints = checkpoints if isinstance(checkpoints, list) else []
    finished_record = finished[-1] if finished and isinstance(finished[-1], Mapping) else {}
    checkpoint = checkpoints[-1] if checkpoints and isinstance(checkpoints[-1], Mapping) else {}
    event_finished = [
        record
        for record in records
        if record.get("event") == "run.finished" and isinstance(record, Mapping)
    ]
    if not finished and event_finished:
        finished = event_finished
        finished_record = finished[-1]
    run_finished_seen = bool(
        lifecycle.get("run_finished_seen", bool(finished) or bool(event_finished))
    )
    return {
        "worker_exit_code": process.get("returncode"),
        "termination_reason": process.get("exit_reason", worker_exit.get("exit_reason")),
        "worker_exception_type": process.get(
            "worker_exception_type", worker_exit.get("worker_exception_type")
        ),
        "worker_exception_message": process.get(
            "worker_exception_message", worker_exit.get("worker_exception_message")
        ),
        "stderr_tail": process.get("stderr_tail", worker_exit.get("stderr_tail")),
        "worker_result_exists": process.get(
            "worker_result_exists", worker_exit.get("worker_result_exists")
        ),
        "evaluator_result_read": process.get(
            "evaluator_result_read", worker_exit.get("evaluator_result_read")
        ),
        "run_finished_seen": run_finished_seen,
        "run_finished_status": finished_record.get("status"),
        "run_finished_reason": finished_record.get("reason"),
        "run_finished_steps": finished_record.get("steps"),
        "checkpoint_terminal_status": checkpoint.get("status"),
        "checkpoint_terminal_finalized": checkpoint.get("terminal_finalized"),
        "checkpoint_count": len(checkpoints),
    }


def summarize_trial_attribution(
    artifact_dir: Path,
    result: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """读取一个 trial 产物并输出可复核的执行 attribution 事实。"""
    result_payload = (
        dict(result)
        if result is not None
        else _read_json_object(artifact_dir / "result.json")
    )
    worker_exit = _read_json_object(artifact_dir / "worker_exit.json")
    diagnostics_path = _diagnostic_path(artifact_dir, result_payload)
    diagnostics, records = _diagnostic_summary(diagnostics_path)
    last_activity = _normalise_last_activity(diagnostics.get("last_activity"))
    if last_activity is None:
        last_activity = _normalise_last_activity(worker_exit.get("last_activity"))
    active_raw = diagnostics.get("active_phases")
    if not isinstance(active_raw, list):
        active_raw = worker_exit.get("active_phases", [])
    active_phases = [dict(item) for item in active_raw if isinstance(item, Mapping)]
    provider_waiting = bool(diagnostics.get("provider_waiting"))
    tool_waiting = bool(diagnostics.get("tool_waiting"))
    if not diagnostics:
        provider_waiting = any(item.get("phase") == "provider" for item in active_phases)
        tool_waiting = any(item.get("phase") == "tool" for item in active_phases)

    outcome = _infer_outcome(result_payload, worker_exit)
    score_status = _infer_score_status(result_payload, outcome)
    root_cause = _infer_root_cause(result_payload, worker_exit, outcome)
    last_phase = last_activity.get("phase") if last_activity else None
    if not isinstance(last_phase, str):
        last_phase = None
    agent_step = last_activity.get("step") if last_activity else None
    if not isinstance(agent_step, int):
        active_steps: list[int] = []
        for item in active_phases:
            step = item.get("step")
            # 布尔值虽是 Python int 子类，但不代表 Agent 的 step 序号。
            if isinstance(step, int) and not isinstance(step, bool):
                active_steps.append(step)
        agent_step = max(active_steps) if active_steps else None
    if agent_step is None:
        metrics = result_payload.get("metrics")
        if isinstance(metrics, Mapping) and isinstance(metrics.get("steps"), int):
            agent_step = metrics["steps"]
    tool_name = last_activity.get("tool_name") if last_activity else None
    if not isinstance(tool_name, str):
        active_tools = [item.get("tool_name") for item in active_phases]
        tool_name = next((item for item in reversed(active_tools) if isinstance(item, str)), None)

    wall_duration = None
    duration_sources: list[Mapping[str, Any]] = [worker_exit]
    worker_process = worker_exit.get("worker_process")
    if isinstance(worker_process, Mapping):
        duration_sources.append(worker_process)
    for source in duration_sources:
        wall_duration = _number(source.get("duration_seconds"))
        if wall_duration is not None:
            break
    if wall_duration is None:
        for record in reversed(records):
            if record.get("record_type") == "execution.finished":
                wall_duration = _number(record.get("duration_seconds"))
                if wall_duration is not None:
                    break
    if wall_duration is None:
        metrics = result_payload.get("metrics")
        if isinstance(metrics, Mapping):
            wall_duration = _number(metrics.get("elapsed_seconds"))

    attribution = _timeout_attribution(
        outcome,
        last_phase,
        active_phases,
        provider_waiting,
        tool_waiting,
    )
    evidence = _worker_evidence(worker_exit, records)
    evidence["direct_attribution"] = _direct_attribution(
        outcome=outcome,
        exit_reason=evidence["termination_reason"],
        exception_type=evidence["worker_exception_type"],
        run_finished_seen=evidence["run_finished_seen"],
        result_read=evidence["evaluator_result_read"],
    )
    return {
        "case_id": result_payload.get("case_id"),
        "trial_id": result_payload.get("trial_id"),
        "classification": result_payload.get("classification", "UNKNOWN"),
        "score_status": score_status,
        "execution_outcome": outcome,
        "root_cause": root_cause,
        "wall_duration": wall_duration,
        "last_activity": last_activity,
        "last_active_phase": last_phase,
        "agent_step": agent_step,
        "tool_name": tool_name,
        "provider_waiting": provider_waiting,
        "tool_waiting": tool_waiting,
        "active_phases": active_phases,
        "evaluation_limit": diagnostics.get("evaluation_limit"),
        "wall_timeout_attribution": attribution,
        **evidence,
        "diagnostics_path": str(diagnostics_path) if diagnostics_path is not None else None,
    }


def aggregate_attribution(trials: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """聚合 execution reliability 与 capability success 的双分母指标。"""
    launched = len(trials)
    scored = sum(item.get("score_status") == "SCORED" for item in trials)
    not_scored = launched - scored
    full = sum(
        item.get("classification") == "FULL" and item.get("score_status") == "SCORED"
        for item in trials
    )

    def rate(numerator: int, denominator: int) -> float:
        return round(numerator / denominator, 4) if denominator else 0.0

    outcomes = Counter(str(item.get("execution_outcome", "UNKNOWN")) for item in trials)
    classifications = Counter(str(item.get("classification", "UNKNOWN")) for item in trials)
    roots = Counter(str(item.get("root_cause", "UNKNOWN")) for item in trials)
    direct = Counter(str(item.get("direct_attribution", "not_applicable")) for item in trials)
    wall_counts = Counter(
        str(item.get("wall_timeout_attribution", "worker/unknown"))
        for item in trials
        if item.get("execution_outcome") == "TRIAL_WALL_TIMEOUT"
    )
    wall_evidence = {name: wall_counts.get(name, 0) for name in _WALL_TIMEOUT_ATTRIBUTIONS}
    return {
        "launched_trials": launched,
        "scored_trials": scored,
        "not_scored_trials": not_scored,
        "full_trials": full,
        "execution_completion_rate": rate(scored, launched),
        "capability_success_rate": rate(full, scored),
        "classification_counts": dict(sorted(classifications.items())),
        "execution_outcome_counts": dict(sorted(outcomes.items())),
        "root_cause_counts": dict(sorted(roots.items())),
        "direct_attribution_counts": dict(sorted(direct.items())),
        "wall_timeout_count": sum(wall_counts.values()),
        "wall_timeout_attribution": wall_evidence,
        "definitions": {
            "execution_completion_rate": "SCORED / LAUNCHED",
            "capability_success_rate": "FULL / SCORED",
            "wall_timeout_attribution": "deadline-time active-phase evidence; not root cause",
        },
        "trials": [dict(item) for item in trials],
    }


def write_trial_attribution(
    artifact_dir: Path,
    result: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """为单个 trial 落盘 attribution.json，并返回同一份内容。"""
    payload = summarize_trial_attribution(artifact_dir, result)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "attribution.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return payload


__all__ = [
    "aggregate_attribution",
    "summarize_trial_attribution",
    "write_trial_attribution",
]
