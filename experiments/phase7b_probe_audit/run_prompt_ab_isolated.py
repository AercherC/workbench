"""按新身份运行隔离修复后的 HC02 两对提示 A/B。"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
for entry in (ROOT, ROOT / "src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from evals.coding_capability_v1.cli import CODING_TOOLS  # noqa: E402
from evals.coding_capability_v1.grader import validate_case  # noqa: E402
from evals.coding_capability_v1.loader import (  # noqa: E402
    LoadedCapabilityCase,
    case_hash,
    discover_hc_v2_test_cases,
)
from evals.coding_capability_v1.provenance import (  # noqa: E402
    evaluation_protocol_hash,
    runtime_baseline_hash,
)
from evals.coding_capability_v1.runner import run_trial  # noqa: E402
from evals.kama_eval.agent.direct_subprocess import DirectSubprocessAgentAdapter  # noqa: E402
from evals.kama_eval.execution_diagnostics import summarize_diagnostics  # noqa: E402
from experiments.phase7b_probe_audit.probe_trace import summarize_probe_actions  # noqa: E402

from kama_claude.core.config import get_config  # noqa: E402
from kama_claude.core.context import DEFAULT_AGENT_SYSTEM_PROMPT  # noqa: E402

RUN_ID = "phase7b-hc02-prompt-ab-isolated-20260929"
PLAN_PATH = HERE / "prompt_ab_plan_isolated_20260929.json"
OFFLINE_RESULT_PATH = HERE / "offline_isolation_result_20260929.json"
OFFLINE_SCRIPT_PATH = HERE / "offline_wiring_check.py"
RUNNER_PATH = Path(__file__).resolve()
VARIANT_PATH = HERE / "prompt_variant.txt"
GRADER_PATH = ROOT / "evals/coding_capability_v1/grader.py"
PARENT_FREEZE_PATH = ROOT / "evals/coding_capability_v1/hc_v2_test_protocol_v2_freeze_manifest.json"
HC_V3_PLAN_PATH = ROOT / "evals/coding_capability_v1/hc_v2_test_protocol_v3_freeze_manifest.json"
REFERENCE_RUN_PATH = (
    ROOT / "eval_output/phase7b-r6-hc-v2-protocol-v3-HC02-20260927/HC02/run_manifest.json"
)
OUTPUT_ROOT = ROOT / "eval_output" / RUN_ID
REPORT_PATH = HERE / "prompt_ab_report_isolated_20260929.md"
PROVIDER = "anthropic"
MODEL = "deepseek-flash"
MAX_STEPS = 50
WALL_TIMEOUT_SECONDS = 360
MAX_MODEL_RESPONSES = 45
MAX_TOKENS_PER_TRIAL = 900_000
MAX_TOKENS_TOTAL = 3_600_000
ORACLE_RUNS = 5
SCHEDULE = ((1, "default"), (1, "variant"), (2, "variant"), (2, "default"))
USAGE_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
)
MUTATION_TOOLS = {"edit", "write_file"}


class TrialEvidenceError(RuntimeError):
    """试验身份或逐请求提示证据不符合预注册要求。"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _canonical_hash(value: Any) -> str:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _load_hc02() -> LoadedCapabilityCase:
    return next(item for item in discover_hc_v2_test_cases() if item.case.case_id == "HC02")


def _frozen_case_hashes() -> tuple[str, str]:
    parent = _read_json(PARENT_FREEZE_PATH)
    protocol_v3 = _read_json(HC_V3_PLAN_PATH)
    old_hash = next(item["case_hash"] for item in parent["cases"] if item["case_id"] == "HC02")
    new_hash = next(
        item["case_hash"]
        for item in protocol_v3["batch_selection"]["cases"]
        if item["case_id"] == "HC02"
    )
    return old_hash, new_hash


def _prepare_plan() -> dict[str, Any]:
    if PLAN_PATH.exists() or OUTPUT_ROOT.exists() or REPORT_PATH.exists():
        raise RuntimeError("isolated HC02 identity already exists; refusing to overwrite it")
    required = (OFFLINE_RESULT_PATH, OFFLINE_SCRIPT_PATH, VARIANT_PATH, REFERENCE_RUN_PATH)
    if not all(path.is_file() for path in required):
        raise RuntimeError("offline evidence, variant source, or frozen reference is missing")
    offline = _read_json(OFFLINE_RESULT_PATH)
    if (
        offline.get("status") != "PASS"
        or offline.get("real_api_called") is not False
        or offline.get("formal_worker_default_arm", {}).get("status") != "PASS"
        or offline.get("formal_worker_variant_arm", {}).get("status") != "PASS"
        or offline.get("cross_process_checkpoint_recovery", {}).get("status") != "PASS"
        or offline.get("partial_timeout_archive", {}).get("status") != "PASS"
    ):
        raise RuntimeError("the isolated zero-API acceptance gate did not pass")

    loaded = _load_hc02()
    old_case_hash, current_case_hash = _frozen_case_hashes()
    parent = _read_json(PARENT_FREEZE_PATH)
    reference = _read_json(REFERENCE_RUN_PATH)
    config = get_config()
    provider = os.environ.get("KAMA_LLM_PROVIDER", PROVIDER).lower()
    if (
        case_hash(loaded) != current_case_hash
        or current_case_hash != old_case_hash
        or CODING_TOOLS != parent.get("tool_whitelist")
        or config.llm.default_model != MODEL
        or provider != PROVIDER
        or reference.get("model") != MODEL
        or reference.get("provider") != PROVIDER
        or reference.get("tool_profile") != "coding-no-subagent"
        or not os.environ.get("ANTHROPIC_API_KEY", "").strip()
    ):
        raise RuntimeError("HC02 source, model/provider, tool profile, or credentials changed")

    preflight = validate_case(loaded, oracle_runs=ORACLE_RUNS)
    if not preflight.valid:
        raise RuntimeError(f"HC02 offline preflight failed: {preflight.errors}")
    appendix = VARIANT_PATH.read_text(encoding="utf-8").strip()
    default_hash = hashlib.sha256(DEFAULT_AGENT_SYSTEM_PROMPT.encode("utf-8")).hexdigest()
    variant_prompt = DEFAULT_AGENT_SYSTEM_PROMPT + "\n\n" + appendix
    variant_hash = hashlib.sha256(variant_prompt.encode("utf-8")).hexdigest()
    identity = {
        "case_id": "HC02",
        "case_version": loaded.case.version,
        "case_hash": current_case_hash,
        "grader_source_sha256": _file_hash(GRADER_PATH),
        "runtime_baseline_hash": runtime_baseline_hash(ROOT),
        "evaluation_protocol_hash": evaluation_protocol_hash(ROOT),
        "model": MODEL,
        "provider": PROVIDER,
        "provider_credential_present": True,
        "tool_profile": "coding-no-subagent",
        "tool_whitelist": CODING_TOOLS,
        "single_agent": True,
        "agent_settings": asdict(config.agent),
        "permission_mode": getattr(config.permission.mode, "value", str(config.permission.mode)),
        "sampling": {
            "max_tokens_per_response": 8192,
            "temperature_parameter_sent": False,
            "top_p_parameter_sent": False,
        },
        "prompts": {
            "default_registered_prompt_sha256": default_hash,
            "variant_registered_prompt_sha256": variant_hash,
            "appendix_sha256": hashlib.sha256(appendix.encode("utf-8")).hexdigest(),
            "variant_source_sha256": _file_hash(VARIANT_PATH),
        },
        "source_hashes": {
            "runner_sha256": _file_hash(RUNNER_PATH),
            "offline_check_sha256": _file_hash(OFFLINE_SCRIPT_PATH),
            "offline_result_sha256": _file_hash(OFFLINE_RESULT_PATH),
        },
    }
    plan: dict[str, Any] = {
        "schema_version": 1,
        "experiment_id": RUN_ID,
        "prepared_at": _now(),
        "question": "隔离修复后，HC02 工作区优先附加提示是否改变 FULL 完成与执行代价？",
        "design": "两对 fresh workspace；Pair 1 为 AB，Pair 2 为 BA；仅系统提示附加段不同。",
        "identity": identity,
        "budget": {
            "schedule": [{"pair": pair, "arm": arm} for pair, arm in SCHEDULE],
            "max_trial_launches_total": 4,
            "max_steps_per_trial": MAX_STEPS,
            "wall_timeout_seconds_per_trial": WALL_TIMEOUT_SECONDS,
            "max_model_responses_per_trial": MAX_MODEL_RESPONSES,
            "max_tokens_per_trial_including_cache": MAX_TOKENS_PER_TRIAL,
            "max_tokens_total_including_cache": MAX_TOKENS_TOTAL,
            "oracle_runs_per_case": ORACLE_RUNS,
            "token_boundary": (
                "每个完整 provider response 后检查；"
                "单个在途响应可能跨过单臂 token 上限。"
            ),
        },
        "primary_metrics": [
            "每个完整 FULL 配对的含缓存 token、响应数、首改前 token/响应数、wall time。",
            "另记 target/regression/hidden correctness、工具 timeout、外部源码探查与 unknown。",
        ],
        "interpretation_rules": [
            "任一 NOT_SCORED 配对不估计提示效果。",
            "最多两对，仅作探索性描述；不报告统计显著性或稳定节流结论。",
            "旧 repeat2 污染批次仅作隔离问题证据，不计入新效果估计。",
            "每个预注册槽最多启动一次，不自动重试；token 用量不完整时停止后续启动。",
        ],
        "preflight": preflight.model_dump(),
        "offline_evidence": {
            "path": OFFLINE_RESULT_PATH.relative_to(ROOT).as_posix(),
            "sha256": _file_hash(OFFLINE_RESULT_PATH),
            "real_api_called": False,
        },
    }
    plan["plan_fingerprint_sha256"] = _canonical_hash(plan)
    _write_json(PLAN_PATH, plan)
    return plan


def _verify_plan(plan: dict[str, Any], loaded: LoadedCapabilityCase) -> None:
    fingerprint = plan.get("plan_fingerprint_sha256")
    unsigned = {key: value for key, value in plan.items() if key != "plan_fingerprint_sha256"}
    identity = plan.get("identity", {})
    source_hashes = identity.get("source_hashes", {})
    config = get_config()
    appendix = VARIANT_PATH.read_text(encoding="utf-8").strip()
    registered_variant = DEFAULT_AGENT_SYSTEM_PROMPT + "\n\n" + appendix
    if (
        fingerprint != _canonical_hash(unsigned)
        or plan.get("experiment_id") != RUN_ID
        or identity.get("case_hash") != case_hash(loaded)
        or source_hashes.get("runner_sha256") != _file_hash(RUNNER_PATH)
        or source_hashes.get("offline_check_sha256") != _file_hash(OFFLINE_SCRIPT_PATH)
        or source_hashes.get("offline_result_sha256") != _file_hash(OFFLINE_RESULT_PATH)
        or identity.get("evaluation_protocol_hash") != evaluation_protocol_hash(ROOT)
        or identity.get("runtime_baseline_hash") != runtime_baseline_hash(ROOT)
        or identity.get("grader_source_sha256") != _file_hash(GRADER_PATH)
        or identity.get("prompts", {}).get("variant_source_sha256") != _file_hash(VARIANT_PATH)
        or identity.get("model") != config.llm.default_model
        or identity.get("provider") != os.environ.get("KAMA_LLM_PROVIDER", PROVIDER).lower()
        or identity.get("tool_whitelist") != CODING_TOOLS
        or identity.get("agent_settings") != asdict(config.agent)
        or identity.get("provider_credential_present")
        != bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
        or identity.get("prompts", {}).get("default_registered_prompt_sha256")
        != hashlib.sha256(DEFAULT_AGENT_SYSTEM_PROMPT.encode("utf-8")).hexdigest()
        or identity.get("prompts", {}).get("variant_registered_prompt_sha256")
        != hashlib.sha256(registered_variant.encode("utf-8")).hexdigest()
        or identity.get("prompts", {}).get("appendix_sha256")
        != hashlib.sha256(appendix.encode("utf-8")).hexdigest()
    ):
        raise RuntimeError("pre-registration identity does not match the current sources")


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


# 从 Bash 观测路径中筛出 HC02 Python 源码文件，忽略评测器自有诊断元数据。
def _bash_source_changes(row: dict[str, Any]) -> list[str]:
    changes = row.get("workspace_changes")
    if row.get("tool_name") != "bash" or not isinstance(changes, list):
        return []
    source_changes: list[str] = []
    for raw_path in changes:
        if not isinstance(raw_path, str):
            continue
        path = raw_path.replace("\\", "/")
        parsed = PurePosixPath(path)
        if parsed.name == ".eval_execution_diagnostics.jsonl":
            continue
        if parsed.suffix.lower() in {".py", ".pyi"}:
            source_changes.append(path)
    return source_changes


# 分开记录结构化编辑和 Bash 源码修改，并以真实修改事件前的用量作为首改指标。
def _first_edit_metrics(events: list[dict[str, Any]]) -> dict[str, Any]:
    structured_positions = [
        index
        for index, row in enumerate(events, start=1)
        if row.get("type") == "tool.call_finished" and row.get("tool_name") in MUTATION_TOOLS
    ]
    bash_source_rows = [
        (index, _bash_source_changes(row))
        for index, row in enumerate(events, start=1)
        if row.get("type") in {"tool.call_finished", "tool.call_failed"}
    ]
    bash_source_rows = [(index, paths) for index, paths in bash_source_rows if paths]
    candidates = [
        *((index, "structured_edit") for index in structured_positions),
        *((index, "bash") for index, _ in bash_source_rows),
    ]
    first_source_change = min(candidates, default=None, key=lambda item: item[0])
    first_source_index = first_source_change[0] if first_source_change else None
    usage = {name: 0 for name in USAGE_FIELDS}
    responses = 0
    if first_source_index is not None:
        for row in events[: first_source_index - 1]:
            if row.get("type") != "llm.usage":
                continue
            responses += 1
            for field in USAGE_FIELDS:
                source = {
                    "cache_read_tokens": "cache_read_input_tokens",
                    "cache_creation_tokens": "cache_creation_input_tokens",
                }.get(field, field)
                usage[field] += int(row.get(source, 0) or 0)
    return {
        "structured_edit_call_count": len(structured_positions),
        "first_structured_edit_event_index": min(structured_positions, default=None),
        "bash_source_change_call_count": len(bash_source_rows),
        "first_bash_source_change_event_index": min(
            (index for index, _ in bash_source_rows), default=None
        ),
        "bash_source_changed_files": sorted(
            {path for _, paths in bash_source_rows for path in paths}
        ),
        "first_source_change_channel": first_source_change[1] if first_source_change else None,
        "first_source_change_event_index": first_source_index,
        "provider_responses_before_first_source_change": (
            responses if first_source_index is not None else None
        ),
        "tokens_before_first_source_change": (
            sum(usage.values()) if first_source_index is not None else None
        ),
    }


def _inspect_trial(
    *, pair: int, arm: str, slot_dir: Path, loaded: LoadedCapabilityCase, plan: dict[str, Any]
) -> dict[str, Any]:
    trial_root = slot_dir / "HC02" / "trial-1"
    result = _read_json(trial_root / "result.json")
    manifest_path = trial_root / "manifest.json"
    agent_manifest = _read_json(manifest_path) if manifest_path.is_file() else {}
    trial_manifest = _read_json(trial_root / "trial_manifest.json")
    diagnostics_path = trial_root / "execution_diagnostics.jsonl"
    diagnostics = _read_jsonl(diagnostics_path)
    prompt_rows = [row for row in diagnostics if row.get("record_type") == "prompt_evidence"]
    expected_prompt_hash = plan["identity"]["prompts"][f"{arm}_registered_prompt_sha256"]
    expected_appendix_hash = plan["identity"]["prompts"]["appendix_sha256"]
    expected_occurrences = 1 if arm == "variant" else 0
    run_ids = agent_manifest.get("run_ids", [])
    if (
        result.get("case_id") != "HC02"
        or result.get("trial_id") != "trial-1"
        or trial_manifest.get("case_hash") != plan["identity"]["case_hash"]
        or trial_manifest.get("evaluation_protocol_hash")
        != plan["identity"]["evaluation_protocol_hash"]
        or trial_manifest.get("runtime_baseline_hash") != plan["identity"]["runtime_baseline_hash"]
        or trial_manifest.get("max_steps") != MAX_STEPS
        or trial_manifest.get("timeout") != WALL_TIMEOUT_SECONDS
        or trial_manifest.get("model_budget_policy")
        != {
            "max_model_responses": MAX_MODEL_RESPONSES,
            "max_tokens_including_cache": MAX_TOKENS_PER_TRIAL,
        }
        or (
            result.get("classification") == "FULL"
            and agent_manifest.get("runtime", {}).get("model") != MODEL
        )
        or len(run_ids) > 1
    ):
        raise TrialEvidenceError("trial case/runtime/budget identity mismatch")
    if prompt_rows and any(
        row.get("experiment_id") != RUN_ID
        or row.get("arm") != arm
        or row.get("system_prompt_sha256") is None
        or row.get("pre_registered_prompt_sha256") != expected_prompt_hash
        or row.get("registered_prompt_present") is not True
        or row.get("pre_registered_appendix_sha256") != expected_appendix_hash
        or row.get("appendix_occurrence_count") != expected_occurrences
        or row.get("appendix_present") is not (expected_occurrences == 1)
        or any(
            key in row
            for key in ("system", "prompt", "registered_prompt", "appendix_text")
        )
        for row in prompt_rows
    ):
        raise TrialEvidenceError("per-request system prompt evidence failed isolation checks")
    if run_ids and (not prompt_rows or {row.get("run_id") for row in prompt_rows} != {run_ids[0]}):
        raise TrialEvidenceError("provider prompt evidence does not identify the HC02 run")

    usage_raw = summarize_diagnostics(diagnostics_path)["token_usage"]
    usage = {field: int(usage_raw.get(field, 0) or 0) for field in USAGE_FIELDS}
    usage["total_tokens_including_cache"] = sum(usage.values())
    usage["provider_response_count"] = int(usage_raw.get("provider_response_count", 0) or 0)
    usage["pending_provider_response"] = usage_raw.get("pending_provider_response")
    usage["token_usage_complete"] = bool(usage_raw.get("token_usage_complete"))

    run_event_paths = sorted((trial_root / "runs").glob("*/events.jsonl"))
    if len(run_event_paths) > 1:
        raise TrialEvidenceError("HC02 produced multiple raw event streams")
    events_path = run_event_paths[0] if run_event_paths else None
    events = _read_jsonl(events_path) if events_path else []
    if events_path:
        event_usage = [row for row in events if row.get("type") == "llm.usage"]
        event_totals = {
            field: sum(
                int(
                    row.get(
                        {
                            "cache_read_tokens": "cache_read_input_tokens",
                            "cache_creation_tokens": "cache_creation_input_tokens",
                        }.get(field, field),
                        0,
                    )
                    or 0
                )
                for row in event_usage
            )
            for field in USAGE_FIELDS
        }
        if len(event_usage) != usage["provider_response_count"] or event_totals != {
            field: usage[field] for field in USAGE_FIELDS
        }:
            raise TrialEvidenceError("raw event usage and safe diagnostics disagree")
    elif result.get("classification") == "FULL":
        raise TrialEvidenceError("FULL trial is missing its raw event stream")

    workspace_value = agent_manifest.get("workspace")
    probe_summary = (
        summarize_probe_actions(events, workspace=Path(workspace_value))
        if events and isinstance(workspace_value, str)
        else None
    )
    first_edit = _first_edit_metrics(events)
    timeout_rows = [
        row
        for row in diagnostics
        if row.get("record_type") == "phase.finished"
        and row.get("phase") == "tool"
        and row.get("outcome") == "TOOL_TIMEOUT"
    ]
    grader = result.get("grader") or {}
    correctness = {
        name: (grader.get(name) or {}).get("passed")
        for name in ("target", "regression", "hidden")
    }
    correctness["workspace_valid"] = grader.get("workspace_valid")
    worker_exit_path = trial_root / "worker_exit.json"
    worker_exit = _read_json(worker_exit_path) if worker_exit_path.is_file() else {}
    wall_time = (result.get("metrics") or {}).get("elapsed_seconds")
    if wall_time is None:
        process_exit = worker_exit.get("worker_process") or {}
        wall_time = process_exit.get("duration_seconds", worker_exit.get("duration_seconds"))
    raw_files = [
        trial_root / "result.json",
        trial_root / "grader.json",
        trial_root / "patch.diff",
        diagnostics_path,
    ]
    if events_path:
        raw_files.append(events_path)
    if worker_exit_path.is_file():
        raw_files.append(worker_exit_path)
    return {
        "pair": pair,
        "arm": arm,
        "classification": result.get("classification"),
        "score_status": result.get("score_status"),
        "execution_outcome": result.get("execution_outcome"),
        "scored_full": (
            result.get("classification") == "FULL"
            and result.get("score_status") == "SCORED"
        ),
        "correctness": correctness,
        "token_usage": usage,
        "wall_time_seconds": wall_time,
        "first_edit": first_edit,
        "tool_timeout_count": len(timeout_rows),
        "tool_timeout_categories": [row.get("command_category", "unknown") for row in timeout_rows],
        "probe_summary": probe_summary,
        "prompt_evidence": {
            "provider_requests": len(prompt_rows),
            "registered_prompt_present_count": sum(
                row.get("registered_prompt_present") is True for row in prompt_rows
            ),
            "appendix_occurrence_counts": [
                row.get("appendix_occurrence_count") for row in prompt_rows
            ],
            "actual_system_prompt_sha256": [row.get("system_prompt_sha256") for row in prompt_rows],
            "raw_prompt_persisted": False,
            "status": "PASS" if prompt_rows else "NO_PROVIDER_REQUEST",
        },
        "raw_event_sha256": _file_hash(events_path) if events_path else None,
        "artifact_sha256": {
            path.relative_to(trial_root).as_posix(): _file_hash(path)
            for path in raw_files
            if path.is_file()
        },
        "artifact_path": trial_root.relative_to(ROOT).as_posix(),
    }


def _compare_pairs(trials: list[dict[str, Any]]) -> list[dict[str, Any]]:
    comparisons: list[dict[str, Any]] = []
    for pair in (1, 2):
        members = {row["arm"]: row for row in trials if row.get("pair") == pair}
        default = members.get("default")
        variant = members.get("variant")
        comparable = all(
            row is not None
            and row.get("scored_full") is True
            and row.get("token_usage", {}).get("token_usage_complete") is True
            for row in (default, variant)
        )
        comparison: dict[str, Any] = {"pair": pair, "comparable_full_pair": comparable}
        if comparable:
            assert default is not None and variant is not None
            fields = (
                ("tokens_including_cache", "total_tokens_including_cache"),
                ("provider_responses", "provider_response_count"),
            )
            comparison["variant_minus_default"] = {
                key: variant["token_usage"][field] - default["token_usage"][field]
                for key, field in fields
            }
            for metric in (
                "tokens_before_first_source_change",
                "provider_responses_before_first_source_change",
            ):
                left = default["first_edit"].get(metric)
                right = variant["first_edit"].get(metric)
                comparison["variant_minus_default"][metric] = (
                    right - left if left is not None and right is not None else None
                )
            left_wall = default.get("wall_time_seconds")
            right_wall = variant.get("wall_time_seconds")
            comparison["variant_minus_default"]["wall_time_seconds"] = (
                right_wall - left_wall if left_wall is not None and right_wall is not None else None
            )
        else:
            comparison["reason"] = "配对两臂未同时达到 SCORED/FULL 且用量完整。"
        comparisons.append(comparison)
    return comparisons


def _render_report(manifest: dict[str, Any]) -> str:
    trials = manifest.get("trials", [])
    lines = [
        "# Phase 7B HC02 工作区优先提示：隔离修复后两对 A/B",
        "",
        f"- 实验身份：`{RUN_ID}`；状态：`{manifest.get('status')}`。",
        f"- 预注册指纹：`{manifest.get('plan_fingerprint_sha256')}`。",
        "- 旧 repeat2 污染批次不纳入任何效果估计。",
        "- 每臂预算：50 steps、360 秒、45 个响应、900,000 含缓存 token；最多四次真实 trial。",
        "- 配置：deepseek-flash / anthropic；temperature、top_p 不发送，单响应 max_tokens=8192。",
        "",
        "## Trial 结果",
        "",
        "| Pair / arm | 评分 | 正确性 (target/regression/hidden) | 含缓存 token | 响应 | "
        "结构化编辑 (次/事件) | Bash 源码修改 (次/事件) | Bash 源文件 | "
        "首源码修改前 token / 响应 | Tool timeout | "
        "外部源码 / 本地 / unknown | Wall 秒 | 提示请求 |",
        "|---|---|---|---:|---:|---|---:|---:|---:|---:|---|---:|---|",
    ]
    for row in trials:
        usage = row.get("token_usage", {})
        first = row.get("first_edit", {})
        correctness = row.get("correctness", {})
        probe = row.get("probe_summary") or {}
        prompt = row.get("prompt_evidence", {})
        structured = (
            f"{first.get('structured_edit_call_count', 0)} / "
            f"{first.get('first_structured_edit_event_index') or '—'}"
        )
        bash_source = (
            f"{first.get('bash_source_change_call_count', 0)} / "
            f"{first.get('first_bash_source_change_event_index') or '—'}"
        )
        bash_files = ", ".join(first.get("bash_source_changed_files", [])) or "—"
        lines.append(
            "| {pair} / {arm} | {score}/{classification} | {target}/{regression}/{hidden} | "
            "{tokens} | {responses} | {structured} | {bash_source} | {bash_files} | "
            "{before_tokens} / {before_responses} | {timeouts} | "
            "{external} / {local} / {unknown} | {wall} | {prompt_status} {prompt_count} |".format(
                pair=row.get("pair"),
                arm=row.get("arm"),
                score=row.get("score_status"),
                classification=row.get("classification"),
                target=correctness.get("target"),
                regression=correctness.get("regression"),
                hidden=correctness.get("hidden"),
                tokens=usage.get("total_tokens_including_cache"),
                responses=usage.get("provider_response_count"),
                structured=structured,
                bash_source=bash_source,
                bash_files=bash_files,
                before_tokens=first.get("tokens_before_first_source_change"),
                before_responses=first.get("provider_responses_before_first_source_change"),
                timeouts=row.get("tool_timeout_count"),
                external=probe.get("external_source_probe_count", "unknown"),
                local=probe.get("local_workspace_probe_count", "unknown"),
                unknown=probe.get("unknown_source_probe_count", "unknown"),
                wall=row.get("wall_time_seconds"),
                prompt_status=prompt.get("status"),
                prompt_count=prompt.get("provider_requests"),
            )
        )
    lines.extend(["", "## FULL 配对比较", ""])
    full_pairs = [row for row in manifest.get("comparisons", []) if row.get("comparable_full_pair")]
    if not full_pairs:
        lines.append("没有可用于提示效果估计的完整 FULL 配对；NOT_SCORED 配对不作比较。")
    else:
        lines.extend(
            [
                "差值按 variant − default 计算。两对最多只支持探索性描述，"
                "不支持显著性或稳定节流结论。",
                "",
                "| Pair | 含缓存 token | 响应 | 首源码修改前 token | 首源码修改前响应 | Wall 秒 |",
                "|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for pair in full_pairs:
            delta = pair["variant_minus_default"]
            lines.append(
                f"| {pair['pair']} | {delta['tokens_including_cache']} | "
                f"{delta['provider_responses']} | {delta['tokens_before_first_source_change']} | "
                f"{delta['provider_responses_before_first_source_change']} | "
                f"{delta['wall_time_seconds']} |"
            )
    lines.extend(
        [
            "",
            "## 旧 Pair 2 default 超时核验",
            "",
            "安全诊断能确认两次 bash 工具调用以 python 类别结束为 TOOL_TIMEOUT，"
            "约 60.266 秒和 120.015 秒；原命令正文未保留，不能从指纹还原原因。",
            "旧 external_probe_count 把 workspace 内读取与 Git 检查误算为 external。"
            "本次使用 external_source_probe_count，只有成功的明确网络取源或 workspace 外"
            " site-packages 源码读取才计 external；不能确认的标 unknown。",
            "",
            "## 提示隔离与结论边界",
            "",
            "零 API worker 捕获确认 default 实际 system 不含 variant，variant 每次仅含一次；"
            "控制文件、SessionStore/checkpoint 与离线捕获位于 Agent workspace 外。"
            "诊断保存每请求 system 哈希和 appendix 出现次数，不保存提示正文。",
            "只有同时达到 SCORED/FULL 且 token usage 完整的配对用于提示比较；"
            "本结果不把 HC08 或旧污染 batch 纳入节流结论。",
            "",
            "## 产物",
            "",
            f"- 预注册计划：`{PLAN_PATH.relative_to(ROOT).as_posix()}`",
            f"- 机器清单：`eval_output/{RUN_ID}/experiment_run_manifest.json`",
            f"- 配对比较：`eval_output/{RUN_ID}/comparison.json`",
            f"- 离线隔离验收：`{OFFLINE_RESULT_PATH.relative_to(ROOT).as_posix()}`",
            "",
        ]
    )
    return "\n".join(lines)


async def _run(plan: dict[str, Any]) -> dict[str, Any]:
    loaded = _load_hc02()
    _verify_plan(plan, loaded)
    if OUTPUT_ROOT.exists():
        raise RuntimeError("output already exists; this identity does not support resume or replay")
    OUTPUT_ROOT.mkdir(parents=True)
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "experiment_id": RUN_ID,
        "plan_fingerprint_sha256": plan["plan_fingerprint_sha256"],
        "started_at": _now(),
        "status": "RUNNING",
        "identity": plan["identity"],
        "budget": plan["budget"],
        "trials": [],
        "comparisons": [],
    }
    _write_json(OUTPUT_ROOT / "experiment_run_manifest.json", manifest)
    appendix = VARIANT_PATH.read_text(encoding="utf-8").strip()
    for index, (pair, arm) in enumerate(SCHEDULE):
        used = sum(
            row.get("token_usage", {}).get("total_tokens_including_cache", 0)
            for row in manifest["trials"]
        )
        if any(
            row.get("token_usage", {}).get("token_usage_complete") is not True
            for row in manifest["trials"]
        ):
            manifest["status"] = "STOPPED_USAGE_INCOMPLETE"
            manifest["stop_reason"] = "previous trial has unclosed provider usage"
            break
        if MAX_TOKENS_TOTAL - used < MAX_TOKENS_PER_TRIAL:
            manifest["status"] = "STOPPED_GLOBAL_TOKEN_RESERVE"
            break

        slot_id = f"pair-{pair:02d}-{arm}"
        slot_dir = OUTPUT_ROOT / slot_id
        prompt_hash = plan["identity"]["prompts"][f"{arm}_registered_prompt_sha256"]
        row: dict[str, Any] = {
            "slot_id": slot_id,
            "pair": pair,
            "arm": arm,
            "launch_state": "LAUNCHING",
            "launch_number": index + 1,
            "started_at": _now(),
            "registered_prompt_sha256": prompt_hash,
        }
        manifest["trials"].append(row)
        _write_json(OUTPUT_ROOT / "experiment_run_manifest.json", manifest)

        case = loaded.case.model_copy(
            update={"max_steps": MAX_STEPS, "timeout": WALL_TIMEOUT_SECONDS}
        )
        execution_case = LoadedCapabilityCase(case=case, case_dir=loaded.case_dir)
        adapter = DirectSubprocessAgentAdapter(
            tool_whitelist=list(CODING_TOOLS),
            max_model_responses=MAX_MODEL_RESPONSES,
            max_tokens_including_cache=MAX_TOKENS_PER_TRIAL,
            system_prompt_override=(
                DEFAULT_AGENT_SYSTEM_PROMPT + "\n\n" + appendix if arm == "variant" else None
            ),
            prompt_evidence={
                "experiment_id": RUN_ID,
                "arm": arm,
                "registered_prompt_sha256": prompt_hash,
                "appendix_sha256": plan["identity"]["prompts"]["appendix_sha256"],
            },
        )
        try:
            await run_trial(
                execution_case,
                adapter,
                slot_dir,
                0,
                evaluation_protocol_digest=plan["identity"]["evaluation_protocol_hash"],
            )
            summary = _inspect_trial(
                pair=pair, arm=arm, slot_dir=slot_dir, loaded=execution_case, plan=plan
            )
            row.update(
                {
                    "launch_state": "VALIDATED",
                    "finished_at": _now(),
                    **summary,
                }
            )
        except TrialEvidenceError as exc:
            row.update(
                {
                    "launch_state": "EVIDENCE_MISMATCH",
                    "finished_at": _now(),
                    "error_type": type(exc).__name__,
                }
            )
            manifest["status"] = "STOPPED_EVIDENCE_MISMATCH"
            manifest["stop_reason"] = "trial evidence failed its pre-registered identity checks"
            _write_json(OUTPUT_ROOT / "experiment_run_manifest.json", manifest)
            break
        except Exception as exc:
            row.update(
                {
                    "launch_state": "HARNESS_ERROR",
                    "finished_at": _now(),
                    "error_type": type(exc).__name__,
                }
            )
            manifest["status"] = "STOPPED_HARNESS_ERROR"
            manifest["stop_reason"] = "trial harness could not validate or archive the slot"
            _write_json(OUTPUT_ROOT / "experiment_run_manifest.json", manifest)
            break
        _write_json(OUTPUT_ROOT / "experiment_run_manifest.json", manifest)
        if row.get("token_usage", {}).get("token_usage_complete") is not True:
            manifest["status"] = "STOPPED_USAGE_INCOMPLETE"
            manifest["stop_reason"] = "provider usage remained incomplete after this slot"
            _write_json(OUTPUT_ROOT / "experiment_run_manifest.json", manifest)
            break

    manifest["comparisons"] = _compare_pairs(manifest["trials"])
    if manifest["status"] == "RUNNING":
        manifest["status"] = "COMPLETE" if len(manifest["trials"]) == 4 else "INCOMPLETE"
    manifest["completed_at"] = _now()
    _write_json(OUTPUT_ROOT / "comparison.json", manifest["comparisons"])
    _write_json(OUTPUT_ROOT / "experiment_run_manifest.json", manifest)
    REPORT_PATH.write_text(_render_report(manifest), encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prepare",
        action="store_true",
        help="只做本地 preflight 并写入不可覆盖的预注册计划，不启动模型请求。",
    )
    args = parser.parse_args()
    if args.prepare:
        plan = _prepare_plan()
        print(
            json.dumps(
                {
                    "status": "PREREGISTERED",
                    "experiment_id": RUN_ID,
                    "plan_fingerprint_sha256": plan["plan_fingerprint_sha256"],
                    "real_api_called": False,
                },
                ensure_ascii=False,
            )
        )
        return
    plan = _read_json(PLAN_PATH)
    manifest = asyncio.run(_run(plan))
    print(
        json.dumps(
            {
                "status": manifest["status"],
                "experiment_id": RUN_ID,
                "trial_count": len(manifest["trials"]),
                "comparable_pair_count": sum(
                    row.get("comparable_full_pair") is True for row in manifest["comparisons"]
                ),
                "report": REPORT_PATH.relative_to(ROOT).as_posix(),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
