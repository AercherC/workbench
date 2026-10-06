"""以独立身份预注册并运行一次 HC08 E-class 兼容行为 trial。"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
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

RUN_ID = "phase7b-hc08-eclass-isolated-20260929"
PLAN_PATH = HERE / "hc08_eclass_plan_isolated_20260929.json"
REPORT_PATH = HERE / "hc08_eclass_report_isolated_20260929.md"
RUNNER_PATH = Path(__file__).resolve()
OFFLINE_RESULT_PATH = HERE / "offline_isolation_result_20260929.json"
OFFLINE_SCRIPT_PATH = HERE / "offline_wiring_check.py"
PARENT_FREEZE_PATH = ROOT / "evals/coding_capability_v1/hc_v2_test_protocol_v2_freeze_manifest.json"
HC02_RUN_MANIFEST_PATH = (
    ROOT / "eval_output/phase7b-hc02-prompt-ab-isolated-20260929/experiment_run_manifest.json"
)
HC02_REPORT_PATH = HERE / "prompt_ab_report_isolated_20260929.md"
OUTPUT_ROOT = ROOT / "eval_output" / RUN_ID
GRADER_PATH = ROOT / "evals/coding_capability_v1/grader.py"
PROVIDER = "anthropic"
MODEL = "deepseek-flash"
ORACLE_RUNS = 5
MAX_MODEL_RESPONSES = 39
MAX_TOKENS_TOTAL = 3_600_000
MAX_TOKENS_TRIAL = 300_000
GLOBAL_TOKEN_RESERVE = 100_000
MUTATION_TOOLS = {"edit", "write_file"}
USAGE_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
)


class TrialEvidenceError(RuntimeError):
    """HC08 trial 身份或逐请求默认提示证据不符合预注册要求。"""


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


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _load_hc08() -> LoadedCapabilityCase:
    return next(item for item in discover_hc_v2_test_cases() if item.case.case_id == "HC08")


def _frozen_hc08_hash() -> str:
    parent = _read_json(PARENT_FREEZE_PATH)
    return next(item["case_hash"] for item in parent["cases"] if item["case_id"] == "HC08")


def _known_hc02_tokens() -> tuple[int, int]:
    manifest = _read_json(HC02_RUN_MANIFEST_PATH)
    total = 0
    for row in manifest.get("trials", []):
        usage = row.get("token_usage") or {}
        if usage.get("token_usage_complete") is not True:
            raise RuntimeError("HC02 ledger contains incomplete provider usage")
        total += int(usage.get("total_tokens_including_cache", 0) or 0)
    return total, max(0, MAX_TOKENS_TOTAL - total)


def _prepare_plan() -> dict[str, Any]:
    if PLAN_PATH.exists() or OUTPUT_ROOT.exists() or REPORT_PATH.exists():
        raise RuntimeError("isolated HC08 identity already exists; refusing to overwrite it")
    required = (
        OFFLINE_RESULT_PATH,
        OFFLINE_SCRIPT_PATH,
        HC02_RUN_MANIFEST_PATH,
        HC02_REPORT_PATH,
        PARENT_FREEZE_PATH,
    )
    if not all(path.is_file() for path in required):
        raise RuntimeError("offline acceptance or completed HC02 evidence is missing")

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

    hc02_manifest = _read_json(HC02_RUN_MANIFEST_PATH)
    if (
        hc02_manifest.get("experiment_id") != "phase7b-hc02-prompt-ab-isolated-20260929"
        or hc02_manifest.get("status") != "COMPLETE"
        or len(hc02_manifest.get("trials", [])) != 4
    ):
        raise RuntimeError("completed HC02 batch identity is missing or incomplete")

    loaded = _load_hc08()
    frozen_hash = _frozen_hc08_hash()
    config = get_config()
    provider = os.environ.get("KAMA_LLM_PROVIDER", PROVIDER).lower()
    known_tokens, remaining_tokens = _known_hc02_tokens()
    trial_token_budget = min(MAX_TOKENS_TRIAL, remaining_tokens - GLOBAL_TOKEN_RESERVE)
    if (
        case_hash(loaded) != frozen_hash
        or config.llm.default_model != MODEL
        or provider != PROVIDER
        or CODING_TOOLS != _read_json(PARENT_FREEZE_PATH).get("tool_whitelist")
        or not os.environ.get("ANTHROPIC_API_KEY", "").strip()
        or trial_token_budget <= 0
    ):
        raise RuntimeError(
            "HC08 source, model/provider, tool profile, credentials, or budget changed"
        )

    preflight = validate_case(loaded, oracle_runs=ORACLE_RUNS)
    if not preflight.valid:
        raise RuntimeError(f"HC08 offline preflight failed: {preflight.errors}")

    prompt_hash = hashlib.sha256(DEFAULT_AGENT_SYSTEM_PROMPT.encode("utf-8")).hexdigest()
    appendix = (HERE / "prompt_variant.txt").read_text(encoding="utf-8").strip()
    identity = {
        "case_id": "HC08",
        "case_version": loaded.case.version,
        "case_hash": frozen_hash,
        "primary_capability": "E",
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
        "prompt": {
            "arm": "default",
            "registered_system_prompt_sha256": prompt_hash,
            "appendix_sha256_for_zero_occurrence_check": hashlib.sha256(
                appendix.encode("utf-8")
            ).hexdigest(),
        },
        "source_hashes": {
            "runner_sha256": _file_hash(RUNNER_PATH),
            "offline_check_sha256": _file_hash(OFFLINE_SCRIPT_PATH),
            "offline_result_sha256": _file_hash(OFFLINE_RESULT_PATH),
            "hc02_manifest_sha256": _file_hash(HC02_RUN_MANIFEST_PATH),
            "hc02_report_sha256": _file_hash(HC02_REPORT_PATH),
        },
    }
    plan: dict[str, Any] = {
        "schema_version": 1,
        "experiment_id": RUN_ID,
        "prepared_at": _now(),
        "question": "HC08 的 E-class 兼容行为变更能否在默认提示下完成并通过冻结评分？",
        "design": "单次 fresh workspace trial；默认系统提示；不与 HC02 或历史 HC08 结果配对。",
        "identity": identity,
        "budget": {
            "trial_launches_total": 1,
            "max_steps": loaded.case.max_steps,
            "wall_timeout_seconds": loaded.case.timeout,
            "max_model_responses": MAX_MODEL_RESPONSES,
            "max_tokens_including_cache": trial_token_budget,
            "hc02_completed_tokens_before_trial": known_tokens,
            "hc02_batch_cap": MAX_TOKENS_TOTAL,
            "remaining_before_hc08": remaining_tokens,
            "reserved_after_hc08_budget": remaining_tokens - trial_token_budget,
            "token_boundary": (
                "每个完整 provider response 后检查；"
                "单个在途响应可能跨过 trial 上限。"
            ),
            "oracle_runs_per_case": ORACLE_RUNS,
        },
        "interpretation_rules": [
            "单个 case trial 只作个案观察，不代表 E-class 总体能力。",
            "NOT_SCORED、usage 不完整或身份检查失败时不重试。",
            "本 trial 独立于 HC02；不进行提示或跨 case 的效果比较。",
        ],
        "preflight": preflight.model_dump(),
        "offline_evidence": {
            "path": OFFLINE_RESULT_PATH.relative_to(ROOT).as_posix(),
            "sha256": _file_hash(OFFLINE_RESULT_PATH),
            "real_api_called": False,
        },
        "hc02_ledger": {
            "path": HC02_RUN_MANIFEST_PATH.relative_to(ROOT).as_posix(),
            "sha256": _file_hash(HC02_RUN_MANIFEST_PATH),
            "known_tokens": known_tokens,
            "status": hc02_manifest["status"],
        },
    }
    plan["plan_fingerprint_sha256"] = _canonical_hash(plan)
    _write_json(PLAN_PATH, plan)
    return plan


def _verify_plan(plan: dict[str, Any], loaded: LoadedCapabilityCase) -> None:
    unsigned = {key: value for key, value in plan.items() if key != "plan_fingerprint_sha256"}
    identity = plan.get("identity", {})
    sources = identity.get("source_hashes", {})
    manifest = _read_json(HC02_RUN_MANIFEST_PATH)
    known_tokens, remaining_tokens = _known_hc02_tokens()
    config = get_config()
    appendix = (HERE / "prompt_variant.txt").read_text(encoding="utf-8").strip()
    expected_budget = min(MAX_TOKENS_TRIAL, remaining_tokens - GLOBAL_TOKEN_RESERVE)
    if (
        plan.get("plan_fingerprint_sha256") != _canonical_hash(unsigned)
        or plan.get("experiment_id") != RUN_ID
        or identity.get("case_hash") != case_hash(loaded)
        or identity.get("case_hash") != _frozen_hc08_hash()
        or identity.get("grader_source_sha256") != _file_hash(GRADER_PATH)
        or identity.get("evaluation_protocol_hash") != evaluation_protocol_hash(ROOT)
        or identity.get("runtime_baseline_hash") != runtime_baseline_hash(ROOT)
        or sources.get("runner_sha256") != _file_hash(RUNNER_PATH)
        or sources.get("offline_check_sha256") != _file_hash(OFFLINE_SCRIPT_PATH)
        or sources.get("offline_result_sha256") != _file_hash(OFFLINE_RESULT_PATH)
        or sources.get("hc02_manifest_sha256") != _file_hash(HC02_RUN_MANIFEST_PATH)
        or sources.get("hc02_report_sha256") != _file_hash(HC02_REPORT_PATH)
        or identity.get("model") != config.llm.default_model
        or identity.get("provider") != os.environ.get("KAMA_LLM_PROVIDER", PROVIDER).lower()
        or identity.get("tool_whitelist") != CODING_TOOLS
        or identity.get("agent_settings") != asdict(config.agent)
        or identity.get("provider_credential_present")
        != bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
        or identity.get("prompt", {}).get("registered_system_prompt_sha256")
        != hashlib.sha256(DEFAULT_AGENT_SYSTEM_PROMPT.encode("utf-8")).hexdigest()
        or identity.get("prompt", {}).get("appendix_sha256_for_zero_occurrence_check")
        != hashlib.sha256(appendix.encode("utf-8")).hexdigest()
        or manifest.get("status") != "COMPLETE"
        or known_tokens != plan.get("budget", {}).get("hc02_completed_tokens_before_trial")
        or expected_budget != plan.get("budget", {}).get("max_tokens_including_cache")
    ):
        raise RuntimeError("HC08 pre-registration identity no longer matches its inputs")


def _first_edit_metrics(events: list[dict[str, Any]]) -> dict[str, int | None]:
    first_edit = next(
        (
            index
            for index, row in enumerate(events)
            if row.get("type") == "tool.call_started" and row.get("tool_name") in MUTATION_TOOLS
        ),
        None,
    )
    usage = {name: 0 for name in USAGE_FIELDS}
    responses = 0
    if first_edit is not None:
        for row in events[:first_edit]:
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
        "first_edit_event_index": first_edit + 1 if first_edit is not None else None,
        "provider_responses_before_first_edit": responses if first_edit is not None else None,
        "tokens_before_first_edit": sum(usage.values()) if first_edit is not None else None,
    }


def _inspect_trial(
    trial_dir: Path, loaded: LoadedCapabilityCase, plan: dict[str, Any]
) -> dict[str, Any]:
    trial_root = trial_dir / "HC08" / "trial-1"
    result = _read_json(trial_root / "result.json")
    trial_manifest = _read_json(trial_root / "trial_manifest.json")
    agent_manifest_path = trial_root / "manifest.json"
    agent_manifest = _read_json(agent_manifest_path) if agent_manifest_path.is_file() else {}
    diagnostics_path = trial_root / "execution_diagnostics.jsonl"
    diagnostics = _read_jsonl(diagnostics_path)
    prompt_rows = [row for row in diagnostics if row.get("record_type") == "prompt_evidence"]
    expected_prompt_hash = plan["identity"]["prompt"]["registered_system_prompt_sha256"]
    expected_appendix_hash = plan["identity"]["prompt"]["appendix_sha256_for_zero_occurrence_check"]
    run_ids = agent_manifest.get("run_ids", [])

    if (
        result.get("case_id") != "HC08"
        or result.get("trial_id") != "trial-1"
        or trial_manifest.get("case_hash") != plan["identity"]["case_hash"]
        or trial_manifest.get("evaluation_protocol_hash")
        != plan["identity"]["evaluation_protocol_hash"]
        or trial_manifest.get("runtime_baseline_hash") != plan["identity"]["runtime_baseline_hash"]
        or trial_manifest.get("max_steps") != plan["budget"]["max_steps"]
        or trial_manifest.get("timeout") != plan["budget"]["wall_timeout_seconds"]
        or trial_manifest.get("model_budget_policy")
        != {
            "max_model_responses": MAX_MODEL_RESPONSES,
            "max_tokens_including_cache": plan["budget"]["max_tokens_including_cache"],
        }
        or (
            result.get("classification") == "FULL"
            and agent_manifest.get("runtime", {}).get("model") != MODEL
        )
        or len(run_ids) > 1
    ):
        raise TrialEvidenceError("HC08 trial case/runtime/budget identity mismatch")

    if prompt_rows and any(
        row.get("experiment_id") != RUN_ID
        or row.get("arm") != "default"
        or row.get("system_prompt_sha256") != expected_prompt_hash
        or row.get("pre_registered_prompt_sha256") != expected_prompt_hash
        or row.get("registered_prompt_present") is not True
        or row.get("pre_registered_appendix_sha256") != expected_appendix_hash
        or row.get("appendix_occurrence_count") != 0
        or row.get("appendix_present") is not False
        or any(key in row for key in ("system", "prompt", "registered_prompt", "appendix_text"))
        for row in prompt_rows
    ):
        raise TrialEvidenceError(
            "per-request default system prompt evidence failed isolation checks"
        )
    if run_ids and (
        not prompt_rows or {row.get("run_id") for row in prompt_rows} != {run_ids[0]}
    ):
        raise TrialEvidenceError("provider prompt evidence does not identify the HC08 run")
    if result.get("classification") == "FULL" and not prompt_rows:
        raise TrialEvidenceError("FULL trial is missing per-request prompt evidence")

    usage_raw = summarize_diagnostics(diagnostics_path)["token_usage"]
    usage = {field: int(usage_raw.get(field, 0) or 0) for field in USAGE_FIELDS}
    usage["total_tokens_including_cache"] = sum(usage.values())
    usage["provider_response_count"] = int(usage_raw.get("provider_response_count", 0) or 0)
    usage["pending_provider_response"] = usage_raw.get("pending_provider_response")
    usage["token_usage_complete"] = bool(usage_raw.get("token_usage_complete"))

    events_paths = sorted((trial_root / "runs").glob("*/events.jsonl"))
    if len(events_paths) > 1:
        raise TrialEvidenceError("HC08 produced multiple raw event streams")
    events_path = events_paths[0] if events_paths else None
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
    raw_files = [trial_root / "result.json", trial_root / "grader.json", trial_root / "patch.diff"]
    if diagnostics_path.is_file():
        raw_files.append(diagnostics_path)
    if events_path:
        raw_files.append(events_path)
    if worker_exit_path.is_file():
        raw_files.append(worker_exit_path)
    return {
        "classification": result.get("classification"),
        "score_status": result.get("score_status"),
        "execution_outcome": result.get("execution_outcome"),
        "correctness": correctness,
        "token_usage": usage,
        "wall_time_seconds": wall_time,
        "first_edit": _first_edit_metrics(events),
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


def _render_report(manifest: dict[str, Any]) -> str:
    trial = manifest.get("trial") or {}
    usage = trial.get("token_usage") or {}
    correctness = trial.get("correctness") or {}
    prompt = trial.get("prompt_evidence") or {}
    probes = trial.get("probe_summary") or {}
    return "\n".join(
        [
            "# Phase 7B HC08 E-class 独立 trial",
            "",
            f"- 实验身份：`{RUN_ID}`；状态：`{manifest.get('status')}`。",
            f"- 预注册指纹：`{manifest.get('plan_fingerprint_sha256')}`。",
            "- 单次 frozen HC08 trial，默认系统提示；不与 HC02 或其他 HC08 结果配对。",
            "",
            "## 结果",
            "",
            "| 评分 | 正确性 (target/regression/hidden) | 含缓存 token | 响应 | "
            "首改前 token / 响应 | Tool timeout | 外部源码 / 本地 / unknown | Wall 秒 | 提示请求 |",
            "|---|---|---:|---:|---:|---:|---|---:|---:|",
            "| {score}/{classification} | {target}/{regression}/{hidden} | {tokens} | "
            "{responses} | {before_tokens} / {before_responses} | {timeouts} | "
            "{external} / {local} / {unknown} | {wall} | {prompt_count} |".format(
                score=trial.get("score_status"),
                classification=trial.get("classification"),
                target=correctness.get("target"),
                regression=correctness.get("regression"),
                hidden=correctness.get("hidden"),
                tokens=usage.get("total_tokens_including_cache"),
                responses=usage.get("provider_response_count"),
                before_tokens=(trial.get("first_edit") or {}).get("tokens_before_first_edit"),
                before_responses=(trial.get("first_edit") or {}).get(
                    "provider_responses_before_first_edit"
                ),
                timeouts=trial.get("tool_timeout_count"),
                external=probes.get("external_source_probe_count", "unknown"),
                local=probes.get("local_workspace_probe_count", "unknown"),
                unknown=probes.get("unknown_source_probe_count", "unknown"),
                wall=trial.get("wall_time_seconds"),
                prompt_count=prompt.get("provider_requests"),
            ),
            "",
            "## 证据边界",
            "",
            "逐请求提示哈希通过且 appendix 出现次数为 0 时，确认本次使用冻结默认提示；"
            "报告不保存提示正文。",
            "一个 HC08 trial 只支持个案描述，不支持 E-class 总体能力或提示效果推断。",
            "含缓存 token 在每个完整 provider response 后检查；最后一个在途响应可能跨过单臂上限。",
            "",
            "## 产物",
            "",
            f"- 预注册计划：`{PLAN_PATH.relative_to(ROOT).as_posix()}`",
            f"- 机器清单：`eval_output/{RUN_ID}/experiment_run_manifest.json`",
            "",
        ]
    )


async def _run(plan: dict[str, Any]) -> dict[str, Any]:
    loaded = _load_hc08()
    _verify_plan(plan, loaded)
    if OUTPUT_ROOT.exists():
        raise RuntimeError("output already exists; this identity does not support replay")

    OUTPUT_ROOT.mkdir(parents=True)
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "experiment_id": RUN_ID,
        "plan_fingerprint_sha256": plan["plan_fingerprint_sha256"],
        "started_at": _now(),
        "status": "RUNNING",
        "identity": plan["identity"],
        "budget": plan["budget"],
    }
    _write_json(OUTPUT_ROOT / "experiment_run_manifest.json", manifest)
    trial_dir = OUTPUT_ROOT / "hc08-eclass"
    adapter = DirectSubprocessAgentAdapter(
        tool_whitelist=list(CODING_TOOLS),
        max_model_responses=MAX_MODEL_RESPONSES,
        max_tokens_including_cache=plan["budget"]["max_tokens_including_cache"],
        prompt_evidence={
            "experiment_id": RUN_ID,
            "arm": "default",
            "registered_prompt_sha256": plan["identity"]["prompt"][
                "registered_system_prompt_sha256"
            ],
            "appendix_sha256": plan["identity"]["prompt"][
                "appendix_sha256_for_zero_occurrence_check"
            ],
        },
    )
    case = loaded.case.model_copy()
    execution_case = LoadedCapabilityCase(case=case, case_dir=loaded.case_dir)
    try:
        await run_trial(
            execution_case,
            adapter,
            trial_dir,
            0,
            evaluation_protocol_digest=plan["identity"]["evaluation_protocol_hash"],
        )
        summary = _inspect_trial(trial_dir, execution_case, plan)
        manifest["trial"] = summary
        manifest["status"] = (
            "COMPLETE"
            if summary.get("score_status") == "SCORED"
            and summary.get("token_usage", {}).get("token_usage_complete") is True
            else "NOT_SCORED"
        )
    except TrialEvidenceError as exc:
        manifest["status"] = "EVIDENCE_MISMATCH"
        manifest["error_type"] = type(exc).__name__
    except Exception as exc:
        manifest["status"] = "HARNESS_ERROR"
        manifest["error_type"] = type(exc).__name__

    manifest["completed_at"] = _now()
    _write_json(OUTPUT_ROOT / "experiment_run_manifest.json", manifest)
    REPORT_PATH.write_text(_render_report(manifest), encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prepare",
        action="store_true",
        help="只运行本地身份与 oracle preflight，并写入不可覆盖的单次试验计划。",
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
                    "trial_token_budget": plan["budget"]["max_tokens_including_cache"],
                    "real_api_called": False,
                },
                ensure_ascii=False,
            )
        )
        return
    if not PLAN_PATH.is_file():
        raise SystemExit("missing pre-registration; run --prepare before any trial")
    result = asyncio.run(_run(_read_json(PLAN_PATH)))
    safe_summary = {
        "status": result.get("status"),
        "experiment_id": RUN_ID,
        "score_status": (result.get("trial") or {}).get("score_status"),
        "classification": (result.get("trial") or {}).get("classification"),
        "real_api_called": True,
        "report": REPORT_PATH.relative_to(ROOT).as_posix(),
    }
    print(json.dumps(safe_summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
