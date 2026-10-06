"""运行 HC02 工作区提示的两臂探索性对照，并锁定评测身份与真实启动上限。"""

from __future__ import annotations

import asyncio
import argparse
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys_path = [str(ROOT), str(ROOT / "src")]
for item in reversed(sys_path):
    if item not in sys.path:
        sys.path.insert(0, item)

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
from evals.coding_capability_v1.runner import run_benchmark  # noqa: E402
from evals.kama_eval.agent.direct_subprocess import DirectSubprocessAgentAdapter  # noqa: E402
from evals.coding_capability_v1.cli import CODING_TOOLS  # noqa: E402
from kama_claude.core.config import get_config  # noqa: E402
from kama_claude.core.context import DEFAULT_AGENT_SYSTEM_PROMPT  # noqa: E402
from scripts.run_hc_v2_budgeted import TrialUsage, read_trial_usage  # noqa: E402


RUN_ID = "phase7b-probe-ab-hc02-20260928"
OUTPUT_ROOT = ROOT / "eval_output" / RUN_ID
PLAN_PATH = HERE / "prompt_ab_plan_20260928.json"
PREFLIGHT_PATH = HERE / "prompt_ab_preflight_20260928.json"
OFFLINE_PATH = HERE / "offline_wiring_result_20260928.json"
AUDIT_PATH = HERE / "audit_traces_result_20260928.json"
PARENT_FREEZE_PATH = ROOT / "evals/coding_capability_v1/hc_v2_test_protocol_v2_freeze_manifest.json"
HC_V3_PLAN_PATH = ROOT / "evals/coding_capability_v1/hc_v2_test_protocol_v3_freeze_manifest.json"
GRADER_PATH = ROOT / "evals/coding_capability_v1/grader.py"
VARIANT_PATH = HERE / "prompt_variant.txt"

CASE_ID = "HC02"
MODEL = "deepseek-flash"
MAX_RESPONSES_PER_TRIAL = 39
MAX_TOKENS_PER_TRIAL = 900_000
MAX_TOTAL_TOKENS = 1_800_000
WALL_TIMEOUT_SECONDS = 120
ORACLE_RUNS = 5
ARM_ORDER = ("default", "variant")
RESOURCE_NOT_SCORED_OUTCOMES = {"MODEL_CALL_LIMIT", "TOKEN_LIMIT"}
USAGE_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)
MUTATION_TOOLS = {"edit", "write_file"}


# 以稳定 JSON 编码计算方案摘要；对象键顺序不改变身份值。
def _canonical_hash(payload: Any) -> str:
    content = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


# 哈希指定文件字节，不读取或输出密钥及其它运行时环境变量。
def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# 原子写出试验身份和状态，进程中断后不允许重放已占用的启动槽。
def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


# 读取 JSON 时兼容 PowerShell UTF-8 BOM，同时保留对象结构校验。
def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


# 汇总原始事件里的四类 token、已完成响应数和含缓存总量。
def _event_usage(events: list[dict[str, Any]]) -> dict[str, int]:
    usage_rows = [row for row in events if row.get("type") == "llm.usage"]
    totals = {
        field: sum(int(row.get(field, 0) or 0) for row in usage_rows)
        for field in USAGE_FIELDS
    }
    totals["provider_response_count"] = len(usage_rows)
    totals["total_tokens_including_cache"] = sum(totals[field] for field in USAGE_FIELDS)
    return totals


# 以调用 ID 将 tool.started 与其 terminal 事件关联，供语义检查和证据引用。
def _tool_calls(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    terminals = {
        str(row.get("tool_use_id")): (index, row)
        for index, row in enumerate(events)
        if row.get("type") in {"tool.call_finished", "tool.call_failed"}
    }
    step = 0
    calls: list[dict[str, Any]] = []
    for index, row in enumerate(events):
        if row.get("type") == "step.started":
            step = int(row.get("step", step))
        if row.get("type") != "tool.call_started":
            continue
        tool_use_id = str(row.get("tool_use_id", ""))
        terminal = terminals.get(tool_use_id)
        params = row.get("params") if isinstance(row.get("params"), dict) else {}
        calls.append(
            {
                "event_line": index + 1,
                "step": step,
                "tool_use_id": tool_use_id,
                "tool": row.get("tool_name"),
                "target": params.get("path") or params.get("command") or params.get("pattern"),
                "completion_line": terminal[0] + 1 if terminal else None,
                "completion_event": terminal[1].get("type") if terminal else "missing",
                "exit_code": terminal[1].get("exit_code") if terminal else None,
            }
        )
    return calls


# 从 trial 原件严格验证评分、case/runtime/protocol 身份和完整用量。
def _inspect_arm(
    arm: str,
    arm_dir: Path,
    identity: dict[str, Any],
    prompt_hash: str,
) -> dict[str, Any]:
    run_manifest_path = arm_dir / "run_manifest.json"
    result_path = arm_dir / CASE_ID / "trial-1" / "result.json"
    trial_root = result_path.parent
    required_files = (
        run_manifest_path,
        trial_root / "trial_manifest.json",
        trial_root / "manifest.json",
        result_path,
        trial_root / "patch.diff",
        trial_root / "execution_diagnostics.jsonl",
    )
    if any(not path.is_file() for path in required_files):
        missing = [str(path.relative_to(ROOT)) for path in required_files if not path.is_file()]
        raise RuntimeError(f"{arm}: raw trial artifacts are incomplete: {missing}")

    run_manifest = _read_json(run_manifest_path)
    trial_manifest = _read_json(trial_root / "trial_manifest.json")
    runtime_manifest = _read_json(trial_root / "manifest.json")
    result = _read_json(result_path)
    if run_manifest.get("model") != MODEL or run_manifest.get("provider") != identity["provider"]:
        raise RuntimeError(f"{arm}: model/provider identity mismatch")
    if (
        run_manifest.get("runtime_baseline_hash") != identity["runtime_baseline_hash"]
        or run_manifest.get("evaluation_protocol_hash") != identity["evaluation_protocol_hash"]
        or run_manifest.get("tool_profile") != "coding-no-subagent"
        or run_manifest.get("budget", {}).get("max_model_responses")
        != MAX_RESPONSES_PER_TRIAL
        or run_manifest.get("budget", {}).get("max_tokens_including_cache")
        != MAX_TOKENS_PER_TRIAL
        or run_manifest.get("budget", {}).get("wall_timeout_seconds", {}).get(CASE_ID)
        != WALL_TIMEOUT_SECONDS
    ):
        raise RuntimeError(f"{arm}: run manifest differs from the recorded experiment identity")
    case_entry = next(
        (item for item in run_manifest.get("cases", []) if item.get("case_id") == CASE_ID),
        {},
    )
    if (
        case_entry.get("hash") != identity["case_hash"]
        or trial_manifest.get("case_hash") != identity["case_hash"]
        or trial_manifest.get("runtime_baseline_hash") != identity["runtime_baseline_hash"]
        or trial_manifest.get("evaluation_protocol_hash") != identity["evaluation_protocol_hash"]
        or trial_manifest.get("model_budget_policy")
        != {
            "max_model_responses": MAX_RESPONSES_PER_TRIAL,
            "max_tokens_including_cache": MAX_TOKENS_PER_TRIAL,
        }
        or runtime_manifest.get("runtime", {}).get("model") != MODEL
        or runtime_manifest.get("runtime", {}).get("case_id") != CASE_ID
        or result.get("case_id") != CASE_ID
        or result.get("trial_id") != "trial-1"
    ):
        raise RuntimeError(f"{arm}: trial identity differs from the prepared HC02 identity")

    event_paths = sorted((trial_root / "runs").glob("*/events.jsonl"))
    if len(event_paths) != 1:
        raise RuntimeError(f"{arm}: expected one original run event stream, found {len(event_paths)}")
    event_path = event_paths[0]
    events = [
        json.loads(line)
        for line in event_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    event_usage = _event_usage(events)
    usage = read_trial_usage(result_path)
    usage_payload = usage.as_dict()
    if not usage.token_usage_complete or usage.total_tokens <= 0:
        raise RuntimeError(f"{arm}: token usage is incomplete or empty")
    for key, usage_key in (
        ("input_tokens", "input_tokens"),
        ("output_tokens", "output_tokens"),
        ("cache_read_input_tokens", "cache_read_tokens"),
        ("cache_creation_input_tokens", "cache_creation_tokens"),
        ("total_tokens_including_cache", "total_tokens_including_cache"),
        ("provider_response_count", "llm_usage_events"),
    ):
        if event_usage[key] != usage_payload[usage_key]:
            raise RuntimeError(f"{arm}: event and evaluator usage disagree for {key}")

    score_status = result.get("score_status")
    outcome = result.get("execution_outcome")
    if score_status not in {"SCORED", "NOT_SCORED"}:
        raise RuntimeError(f"{arm}: score status is missing or invalid")
    if score_status == "NOT_SCORED" and outcome not in RESOURCE_NOT_SCORED_OUTCOMES:
        raise RuntimeError(f"{arm}: NOT_SCORED is not an allowed resource-limit outcome")
    if result.get("classification") == "INFRA_ABORT":
        raise RuntimeError(f"{arm}: infrastructure abort blocks the next real launch")

    first_mutation = next(
        (
            index
            for index, row in enumerate(events)
            if row.get("type") == "tool.call_started"
            and row.get("tool_name") in MUTATION_TOOLS
        ),
        None,
    )
    pre_mutation_usage = (
        _event_usage(events[:first_mutation])
        if first_mutation is not None
        else {**{field: 0 for field in USAGE_FIELDS}, "provider_response_count": 0,
              "total_tokens_including_cache": 0}
    )
    calls = _tool_calls(events)
    trial_files = {
        "run_manifest": run_manifest_path,
        "trial_manifest": trial_root / "trial_manifest.json",
        "manifest": trial_root / "manifest.json",
        "result": result_path,
        "events": event_path,
        "patch": trial_root / "patch.diff",
        "execution_diagnostics": trial_root / "execution_diagnostics.jsonl",
    }
    return {
        "arm": arm,
        "prompt_sha256": prompt_hash,
        "case_hash": trial_manifest["case_hash"],
        "runtime_baseline_hash": trial_manifest["runtime_baseline_hash"],
        "evaluation_protocol_hash": trial_manifest["evaluation_protocol_hash"],
        "grader_source_sha256": identity["grader_source_sha256"],
        "model": run_manifest["model"],
        "provider": run_manifest["provider"],
        "score_status": score_status,
        "classification": result.get("classification"),
        "execution_outcome": outcome,
        "score_reason": result.get("score_reason"),
        "is_scored_full": score_status == "SCORED" and result.get("classification") == "FULL",
        "token_usage": {
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_read_tokens": usage.cache_read_tokens,
            "cache_creation_tokens": usage.cache_creation_tokens,
            "total_tokens_including_cache": usage.total_tokens,
            "provider_response_count": usage.llm_usage_events,
            "token_usage_complete": usage.token_usage_complete,
        },
        "first_mutation": (
            {
                "event_line": first_mutation + 1,
                "tool": events[first_mutation].get("tool_name"),
                "target": (events[first_mutation].get("params") or {}).get("path"),
                "completed_responses_before_mutation": pre_mutation_usage[
                    "provider_response_count"
                ],
                "tokens_before_mutation": pre_mutation_usage[
                    "total_tokens_including_cache"
                ],
                "usage_components_before_mutation": pre_mutation_usage,
            }
            if first_mutation is not None
            else None
        ),
        "wall_time_seconds": result.get("metrics", {}).get("elapsed_seconds"),
        "calls": calls,
        "raw_event_lines": len(events),
        "event_sha256": _file_hash(event_path),
        "raw_artifact_sha256": {
            key: _file_hash(path) for key, path in trial_files.items()
        },
        "paths": {
            key: path.relative_to(ROOT).as_posix() for key, path in trial_files.items()
        },
        "result_metrics": result.get("metrics", {}),
        "grader": result.get("grader"),
    }


# 在每臂启动前复核方案、case、scorer、runtime、protocol 和提示字节未漂移。
def _verify_locked_identity(
    loaded: LoadedCapabilityCase,
    identity: dict[str, Any],
    prompt_by_arm: dict[str, str],
) -> None:
    current = {
        "case_hash": case_hash(loaded),
        "grader_source_sha256": _file_hash(GRADER_PATH),
        "runtime_baseline_hash": runtime_baseline_hash(ROOT),
        "evaluation_protocol_hash": evaluation_protocol_hash(ROOT),
        "runner_sha256": _file_hash(Path(__file__)),
        "plan_file_sha256": _file_hash(PLAN_PATH),
        "default_prompt_sha256": hashlib.sha256(
            DEFAULT_AGENT_SYSTEM_PROMPT.encode("utf-8")
        ).hexdigest(),
        "variant_prompt_sha256": hashlib.sha256(
            prompt_by_arm["variant"].encode("utf-8")
        ).hexdigest(),
    }
    for key, value in current.items():
        expected_key = {
            "default_prompt_sha256": "prompt_hashes",
            "variant_prompt_sha256": "prompt_hashes",
        }.get(key, key)
        if expected_key == "prompt_hashes":
            arm = "default" if key == "default_prompt_sha256" else "variant"
            expected = identity["prompt_hashes"][arm]["effective_prompt_sha256"]
        else:
            expected = identity[expected_key]
        if value != expected:
            raise RuntimeError(f"locked experiment identity changed before launch: {key}")

    config = get_config()
    provider = os.environ.get("KAMA_LLM_PROVIDER", "anthropic").lower()
    if config.llm.default_model != identity["model"] or provider != identity["provider"]:
        raise RuntimeError("configured model/provider changed after identity was recorded")
    credential_variable = "OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY"
    if not os.environ.get(credential_variable, "").strip():
        raise RuntimeError("configured provider credential disappeared before launch")


# 建立不可覆盖的新计划；所有预检与身份校验都在第一次真实启动前完成并落盘。
def _prepare_identity() -> tuple[LoadedCapabilityCase, dict[str, str], dict[str, Any]]:
    if OUTPUT_ROOT.exists() and any(OUTPUT_ROOT.iterdir()):
        raise RuntimeError(f"experiment output already exists; refusing any retry: {OUTPUT_ROOT}")
    if PLAN_PATH.exists() or PREFLIGHT_PATH.exists():
        raise RuntimeError("dated experiment plan/preflight already exists; refusing to overwrite")
    if not OFFLINE_PATH.is_file() or not AUDIT_PATH.is_file():
        raise RuntimeError("saved zero-API audit and wiring evidence is required before launch")

    offline = _read_json(OFFLINE_PATH)
    if (
        offline.get("status") != "PASS"
        or offline.get("real_api_called") is not False
        or offline.get("formal_worker_default_arm", {}).get("status") != "PASS"
        or offline.get("formal_worker_variant_arm", {}).get("status") != "PASS"
        or offline.get("cross_process_checkpoint_recovery", {}).get("status") != "PASS"
    ):
        raise RuntimeError("saved zero-API wiring evidence did not pass")
    audit_document = _read_json(AUDIT_PATH)
    audit = audit_document.get("trials") if isinstance(audit_document, dict) else None
    if not isinstance(audit, list) or len(audit) != 6:
        raise RuntimeError("saved six-trajectory audit output is incomplete")
    for row in audit:
        checks = row.get("cross_checks", {})
        if not checks or not all(value is True for value in checks.values()):
            raise RuntimeError("saved trajectory usage audit has an unresolved cross-check")

    parent_freeze = _read_json(PARENT_FREEZE_PATH)
    hc_v3_plan = _read_json(HC_V3_PLAN_PATH)
    loaded_cases = discover_hc_v2_test_cases()
    loaded = next((item for item in loaded_cases if item.case.case_id == CASE_ID), None)
    if loaded is None:
        raise RuntimeError("frozen HC02 case was not discovered")
    expected_case_hash = next(
        item["case_hash"] for item in hc_v3_plan["batch_selection"]["cases"]
        if item.get("case_id") == CASE_ID
    )
    if (
        case_hash(loaded) != expected_case_hash
        or expected_case_hash
        != next(item["case_hash"] for item in parent_freeze["cases"] if item["case_id"] == CASE_ID)
    ):
        raise RuntimeError("HC02 case hash differs from its frozen source")

    config = get_config()
    provider = os.environ.get("KAMA_LLM_PROVIDER", "anthropic").lower()
    if config.llm.default_model != MODEL:
        raise RuntimeError(f"configured model is not the frozen {MODEL}")
    old_run_manifest = _read_json(
        ROOT
        / "eval_output/phase7b-r6-hc-v2-protocol-v3-HC02-20260927/HC02/run_manifest.json"
    )
    if (
        old_run_manifest.get("model") != config.llm.default_model
        or old_run_manifest.get("provider") != provider
        or old_run_manifest.get("tool_profile") != "coding-no-subagent"
        or old_run_manifest.get("budget", {}).get("wall_timeout_seconds", {}).get(CASE_ID)
        != WALL_TIMEOUT_SECONDS
    ):
        raise RuntimeError("current model/provider/tool profile differs from the existing HC02 setup")
    if CODING_TOOLS != parent_freeze.get("tool_whitelist"):
        raise RuntimeError("coding tool whitelist differs from the frozen HC02 configuration")
    credential_variable = "OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY"
    credential_present = bool(os.environ.get(credential_variable, "").strip())
    if provider not in {"openai", "anthropic"} or not credential_present:
        raise RuntimeError("configured provider credential is unavailable")

    preflight = validate_case(loaded, oracle_runs=ORACLE_RUNS)
    _write_json(PREFLIGHT_PATH, preflight.model_dump())
    if not preflight.valid or preflight.oracle_runs_passed != ORACLE_RUNS:
        raise RuntimeError("HC02 validate_case(oracle_runs=5) failed; no real launch allowed")

    variant_text = VARIANT_PATH.read_text(encoding="utf-8").strip()
    default_prompt = DEFAULT_AGENT_SYSTEM_PROMPT
    variant_prompt = default_prompt + "\n\n" + variant_text
    prompts = {
        "default": default_prompt,
        "variant": variant_prompt,
    }
    grader_hash = _file_hash(GRADER_PATH)
    runtime_hash = runtime_baseline_hash(ROOT)
    current_protocol_hash = evaluation_protocol_hash(ROOT)
    frozen_runtime_hash = parent_freeze["runtime_baseline_hash"]
    frozen_protocol_hash = parent_freeze["evaluation_protocol_hash"]
    if runtime_hash != frozen_runtime_hash:
        raise RuntimeError("current Agent Runtime hash differs from the frozen HC02 runtime")

    plan_core: dict[str, Any] = {
        "schema_version": 1,
        "experiment_id": RUN_ID,
        "prepared_at": datetime.now(UTC).isoformat(),
        "question": "同一 HC02、模型、评分器与预算下，附加工作区优先提示是否改变是否获得可评分 FULL？",
        "design": "exploratory paired two-arm comparison; one fresh HC02 trial per arm",
        "arm_order": list(ARM_ORDER),
        "arms": {
            arm: {
                "prompt_kind": "default" if arm == "default" else "default_plus_probe_audit_appendix",
                "prompt_source": (
                    "src/kama_claude/core/context.py::DEFAULT_AGENT_SYSTEM_PROMPT"
                    if arm == "default"
                    else "src/kama_claude/core/context.py::DEFAULT_AGENT_SYSTEM_PROMPT + "
                    "experiments/phase7b_probe_audit/prompt_variant.txt"
                ),
                "effective_prompt_sha256": hashlib.sha256(prompts[arm].encode("utf-8")).hexdigest(),
                "appendix_sha256": (
                    hashlib.sha256(variant_text.encode("utf-8")).hexdigest()
                    if arm == "variant"
                    else None
                ),
            }
            for arm in ARM_ORDER
        },
        "identity": {
            "case_id": CASE_ID,
            "case_hash": case_hash(loaded),
            "case_hash_algorithm": "sha256(sorted relative path NUL file bytes; v2 caches excluded)",
            "grader_source": GRADER_PATH.relative_to(ROOT).as_posix(),
            "grader_source_sha256": grader_hash,
            "runtime_baseline_hash": runtime_hash,
            "evaluation_protocol_hash": current_protocol_hash,
            "prior_frozen_protocol_hash": frozen_protocol_hash,
            "prior_frozen_runtime_hash": frozen_runtime_hash,
            "protocol_hash_note": (
                "The current evaluator protocol hash is recorded separately because the "
                "pre-existing evaluator tree and this minimal adapter/worker wiring differ "
                "from the 2026-09-27 frozen protocol."
            ),
            "runner_source": Path(__file__).resolve().relative_to(ROOT).as_posix(),
            "runner_sha256": _file_hash(Path(__file__)),
            "plan_hash_algorithm": "sha256(canonical UTF-8 JSON; sorted keys, compact separators)",
        },
        "configuration": {
            "model": config.llm.default_model,
            "provider": provider,
            "credential_variable": credential_variable,
            "credential_present": credential_present,
            "tool_whitelist": CODING_TOOLS,
            "tool_profile": "coding-no-subagent",
            "single_agent": True,
            "max_steps": loaded.case.max_steps,
            "wall_timeout_seconds": WALL_TIMEOUT_SECONDS,
            "provider_attempt_timeout_seconds": None,
            "provider_stream_idle_timeout_seconds": None,
        },
        "budget": {
            "max_trial_launches_total": 2,
            "max_trials_per_arm": 1,
            "max_model_responses_per_arm": MAX_RESPONSES_PER_TRIAL,
            "max_tokens_per_arm_including_cache": MAX_TOKENS_PER_TRIAL,
            "max_tokens_total_including_cache": MAX_TOTAL_TOKENS,
            "usage_fields": list(USAGE_FIELDS),
            "check_boundary": "after each completed provider response and before the next request",
            "in_flight_response_may_cross_token_cap": True,
            "oracle_runs_per_case": ORACLE_RUNS,
        },
        "stopping_rules": [
            "Do not launch either real arm unless the saved zero-API checks, HC02 case identity, grader/runtime/protocol identity, model/provider/credential presence, and validate_case(oracle_runs=5) all pass.",
            "Run default then variant sequentially, one fresh fixture trial each, through the same run_benchmark/grader/worker chain.",
            "Stop after any identity mismatch, incomplete usage, missing raw artifact, worker/provider/harness/grader infrastructure failure, or non-resource NOT_SCORED result.",
            "If an arm is NOT_SCORED only because MODEL_CALL_LIMIT or TOKEN_LIMIT and usage plus identity are complete, record it as resource outcome and continue to the other arm once.",
            "Never retry or resume either arm; never launch HC08; never use the historical HC02 run as the A/B control.",
            "NOT_SCORED is not capability success; one pair is exploratory and cannot establish statistical evidence."
        ],
        "offline_evidence": {
            "audit_traces_path": AUDIT_PATH.relative_to(ROOT).as_posix(),
            "audit_traces_sha256": _file_hash(AUDIT_PATH),
            "offline_wiring_path": OFFLINE_PATH.relative_to(ROOT).as_posix(),
            "offline_wiring_sha256": _file_hash(OFFLINE_PATH),
            "real_api_called": False,
        },
        "preflight": preflight.model_dump(),
    }
    plan_fingerprint = _canonical_hash(plan_core)
    plan = {**plan_core, "plan_fingerprint_sha256": plan_fingerprint}
    _write_json(PLAN_PATH, plan)

    identity = {
        "experiment_id": RUN_ID,
        "output_root": OUTPUT_ROOT.relative_to(ROOT).as_posix(),
        "plan_path": PLAN_PATH.relative_to(ROOT).as_posix(),
        "plan_file_sha256": _file_hash(PLAN_PATH),
        "plan_fingerprint_sha256": plan_fingerprint,
        "case_hash": case_hash(loaded),
        "grader_source_sha256": grader_hash,
        "runtime_baseline_hash": runtime_hash,
        "evaluation_protocol_hash": current_protocol_hash,
        "prior_frozen_protocol_hash": frozen_protocol_hash,
        "runner_sha256": _file_hash(Path(__file__)),
        "model": config.llm.default_model,
        "provider": provider,
        "prompt_hashes": {
            arm: {
                "effective_prompt_sha256": hashlib.sha256(prompts[arm].encode("utf-8")).hexdigest(),
                "appendix_sha256": plan_core["arms"][arm]["appendix_sha256"],
            }
            for arm in ARM_ORDER
        },
    }
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=False)
    identity_path = OUTPUT_ROOT / "experiment_identity.json"
    _write_json(identity_path, identity)
    state = {
        "experiment_id": RUN_ID,
        "status": "PREPARED",
        "max_trial_launches": 2,
        "launched_trial_count": 0,
        "planned_arm_order": list(ARM_ORDER),
        "trials": [],
        "usage": TrialUsage().as_dict(),
        "max_tokens_total_including_cache": MAX_TOTAL_TOKENS,
        "plan_file_sha256": identity["plan_file_sha256"],
        "plan_fingerprint_sha256": plan_fingerprint,
        "identity_file_sha256": _file_hash(identity_path),
    }
    _write_json(OUTPUT_ROOT / "experiment_run_manifest.json", state)
    return loaded, prompts, identity


# 载入已记录身份并确认尚无真实启动槽被使用。
def _load_prepared_identity() -> tuple[LoadedCapabilityCase, dict[str, str], dict[str, Any]]:
    if not PLAN_PATH.is_file() or not PREFLIGHT_PATH.is_file() or not OUTPUT_ROOT.is_dir():
        raise RuntimeError("a prepared plan and preflight are required")
    identity_path = OUTPUT_ROOT / "experiment_identity.json"
    state_path = OUTPUT_ROOT / "experiment_run_manifest.json"
    if not identity_path.is_file() or not state_path.is_file():
        raise RuntimeError("prepared identity/run manifest is incomplete")
    plan = _read_json(PLAN_PATH)
    identity = _read_json(identity_path)
    state = _read_json(state_path)
    plan_body = {key: value for key, value in plan.items() if key != "plan_fingerprint_sha256"}
    if (
        _file_hash(PLAN_PATH) != identity.get("plan_file_sha256")
        or _file_hash(identity_path) != state.get("identity_file_sha256")
        or _canonical_hash(plan_body) != plan.get("plan_fingerprint_sha256")
        or plan.get("plan_fingerprint_sha256") != identity.get("plan_fingerprint_sha256")
        or state.get("status") != "PREPARED"
        or state.get("launched_trial_count") != 0
        or state.get("trials") != []
    ):
        raise RuntimeError("prepared identity is changed, incomplete, or already consumed")
    for evidence_key, path in (
        ("audit_traces_sha256", AUDIT_PATH),
        ("offline_wiring_sha256", OFFLINE_PATH),
    ):
        if _file_hash(path) != plan["offline_evidence"][evidence_key]:
            raise RuntimeError(f"saved offline evidence changed: {evidence_key}")
    preflight = _read_json(PREFLIGHT_PATH)
    if not preflight.get("valid") or preflight.get("oracle_runs_passed") != ORACLE_RUNS:
        raise RuntimeError("saved five-run HC02 preflight is invalid")

    loaded = next(
        (
            item
            for item in discover_hc_v2_test_cases()
            if item.case.case_id == CASE_ID
        ),
        None,
    )
    if loaded is None:
        raise RuntimeError("frozen HC02 case was not discovered")
    variant_text = VARIANT_PATH.read_text(encoding="utf-8").strip()
    prompts = {
        "default": DEFAULT_AGENT_SYSTEM_PROMPT,
        "variant": DEFAULT_AGENT_SYSTEM_PROMPT + "\n\n" + variant_text,
    }
    _verify_locked_identity(loaded, identity, prompts)
    if (
        identity.get("case_hash") != plan["identity"]["case_hash"]
        or identity.get("grader_source_sha256") != plan["identity"]["grader_source_sha256"]
        or identity.get("runtime_baseline_hash") != plan["identity"]["runtime_baseline_hash"]
        or identity.get("evaluation_protocol_hash")
        != plan["identity"]["evaluation_protocol_hash"]
    ):
        raise RuntimeError("identity record differs from the prepared experiment plan")
    return loaded, prompts, identity


# 运行两个 fresh trial；每次只占用一个启动槽，资源限额删失后仍可完成配对。
async def _execute(
    loaded: LoadedCapabilityCase,
    prompts: dict[str, str],
    identity: dict[str, Any],
) -> dict[str, Any]:
    state_path = OUTPUT_ROOT / "experiment_run_manifest.json"
    state = _read_json(state_path)
    summaries: list[dict[str, Any]] = []
    stop_reason: str | None = None
    for arm in ARM_ORDER:
        _verify_locked_identity(loaded, identity, prompts)
        if state["launched_trial_count"] >= 2:
            stop_reason = "TWO_LAUNCH_LIMIT"
            break
        arm_dir = OUTPUT_ROOT / arm
        state["status"] = "RUNNING"
        state["launched_trial_count"] += 1
        launch = {
            "arm": arm,
            "launch_slot_consumed": True,
            "launch_state": "LAUNCHING",
            "prompt_sha256": identity["prompt_hashes"][arm]["effective_prompt_sha256"],
            "usage": TrialUsage(token_usage_complete=False).as_dict(),
        }
        state["trials"].append(launch)
        state["current_arm"] = arm
        _write_json(state_path, state)

        adapter = DirectSubprocessAgentAdapter(
            tool_whitelist=list(CODING_TOOLS),
            max_model_responses=MAX_RESPONSES_PER_TRIAL,
            max_tokens_including_cache=MAX_TOKENS_PER_TRIAL,
            system_prompt_override=prompts[arm] if arm == "variant" else None,
        )
        try:
            _preflight, trials = await run_benchmark(
                [loaded],
                adapter,
                arm_dir,
                representative_cases=set(),
                resume_from=None,
            )
        except Exception as exc:
            launch.update(
                {
                    "launch_state": "FAILED_OR_AMBIGUOUS",
                    "error_type": type(exc).__name__,
                }
            )
            state["status"] = "STOPPED"
            state["stop_reason"] = "HARNESS_OR_IDENTITY_FAILURE"
            state["current_arm"] = None
            _write_json(state_path, state)
            stop_reason = state["stop_reason"]
            break
        if len(trials) != 1:
            launch["launch_state"] = "MISSING_TRIAL_RESULT"
            state["status"] = "STOPPED"
            state["stop_reason"] = "TRIAL_RESULT_MISSING"
            state["current_arm"] = None
            _write_json(state_path, state)
            stop_reason = state["stop_reason"]
            break

        try:
            summary = _inspect_arm(
                arm,
                arm_dir,
                identity,
                identity["prompt_hashes"][arm]["effective_prompt_sha256"],
            )
        except Exception as exc:
            launch.update(
                {
                    "launch_state": "IDENTITY_OR_USAGE_VALIDATION_FAILED",
                    "error_type": type(exc).__name__,
                }
            )
            state["status"] = "STOPPED"
            state["stop_reason"] = "POST_TRIAL_VALIDATION_FAILED"
            state["current_arm"] = None
            _write_json(state_path, state)
            stop_reason = state["stop_reason"]
            break

        launch.update(
            {
                "launch_state": "FINISHED",
                "score_status": summary["score_status"],
                "classification": summary["classification"],
                "execution_outcome": summary["execution_outcome"],
                "usage": summary["token_usage"],
                "result_path": summary["paths"]["result"],
            }
        )
        summaries.append(summary)
        state["current_arm"] = None
        state["usage"] = {
            field: sum(item["token_usage"][field] for item in summaries)
            for field in (
                "input_tokens",
                "output_tokens",
                "cache_read_tokens",
                "cache_creation_tokens",
                "provider_response_count",
                "total_tokens_including_cache",
            )
        }
        state["usage"]["token_usage_complete"] = all(
            item["token_usage"]["token_usage_complete"] for item in summaries
        )
        if summary["score_status"] == "NOT_SCORED":
            if summary["execution_outcome"] not in RESOURCE_NOT_SCORED_OUTCOMES:
                stop_reason = "NON_RESOURCE_NOT_SCORED"
            else:
                launch["continuation_reason"] = "RESOURCE_LIMIT_WITH_COMPLETE_USAGE"
        if summary["execution_outcome"] in {
            "UNKNOWN",
            "TRIAL_WALL_TIMEOUT",
            "WORKER_ERROR",
            "HARNESS_ERROR",
            "PROVIDER_ERROR",
            "PROVIDER_ATTEMPT_TIMEOUT",
            "PROVIDER_STREAM_IDLE_TIMEOUT",
            "TOKEN_USAGE_UNAVAILABLE",
        }:
            stop_reason = "INFRASTRUCTURE_OR_USAGE_FAILURE"
        if (
            stop_reason is None
            and state["usage"]["total_tokens_including_cache"] >= MAX_TOTAL_TOKENS
        ):
            stop_reason = "TOTAL_TOKEN_BUDGET_REACHED"

        state["status"] = "STOPPED" if stop_reason else "RUNNING"
        if stop_reason:
            state["stop_reason"] = stop_reason
        _write_json(state_path, state)
        if stop_reason:
            break

    if stop_reason is None and len(summaries) == 2:
        state["status"] = "COMPLETE"
        state["stop_reason"] = "BOTH_ARMS_COMPLETED"
    elif stop_reason is None:
        state["status"] = "STOPPED"
        state["stop_reason"] = "EXPECTED_ARM_NOT_STARTED"
    state["completed_at"] = datetime.now(UTC).isoformat()
    _write_json(state_path, state)

    comparison = _comparison(summaries, stop_reason)
    comparison["experiment_id"] = RUN_ID
    comparison["plan_file_sha256"] = identity["plan_file_sha256"]
    comparison["plan_fingerprint_sha256"] = identity["plan_fingerprint_sha256"]
    _write_json(OUTPUT_ROOT / "comparison.json", comparison)
    return comparison


# 计算两臂差值；未评分结果保留资源事实，不映射为能力成功或失败。
def _comparison(summaries: list[dict[str, Any]], stop_reason: str | None) -> dict[str, Any]:
    by_arm = {item["arm"]: item for item in summaries}
    metrics = (
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_creation_tokens",
        "total_tokens_including_cache",
        "provider_response_count",
        "wall_time_seconds",
    )
    deltas: dict[str, int | float | None] = {}
    if "default" in by_arm and "variant" in by_arm:
        for key in metrics:
            left = by_arm["default"].get("token_usage", {}).get(key)
            right = by_arm["variant"].get("token_usage", {}).get(key)
            if key == "wall_time_seconds":
                left = by_arm["default"].get(key)
                right = by_arm["variant"].get(key)
            deltas[key] = right - left if isinstance(left, (int, float)) and isinstance(right, (int, float)) else None
        default_full = by_arm["default"]["is_scored_full"]
        variant_full = by_arm["variant"]["is_scored_full"]
        deltas["scored_full_binary"] = int(variant_full) - int(default_full)
    else:
        deltas = {key: None for key in (*metrics, "scored_full_binary")}
    return {
        "status": "COMPLETE" if len(by_arm) == 2 else "INCOMPLETE",
        "stop_reason": stop_reason,
        "primary": {
            arm: {
                "score_status": item["score_status"],
                "classification": item["classification"],
                "scored_full": item["is_scored_full"],
            }
            for arm, item in by_arm.items()
        },
        "arm_summaries": summaries,
        "variant_minus_default": deltas,
        "interpretation_boundary": (
            "A single paired HC02 run is exploratory. NOT_SCORED records resource/process "
            "outcome only and is never counted as capability success."
        ),
    }


# 明确区分 prepare 与 execute，便于在真实模型调用前复核落盘身份。
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare-only", action="store_true")
    mode.add_argument("--execute-prepared", action="store_true")
    args = parser.parse_args()
    try:
        if args.prepare_only:
            loaded, _prompts, identity = _prepare_identity()
            print(
                json.dumps(
                    {
                        "status": "PREPARED",
                        "case_hash": identity["case_hash"],
                        "grader_source_sha256": identity["grader_source_sha256"],
                        "runtime_baseline_hash": identity["runtime_baseline_hash"],
                        "evaluation_protocol_hash": identity["evaluation_protocol_hash"],
                        "plan_file_sha256": identity["plan_file_sha256"],
                        "runner_sha256": identity["runner_sha256"],
                        "output_root": OUTPUT_ROOT.relative_to(ROOT).as_posix(),
                        "oracle_runs_passed": ORACLE_RUNS,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        loaded, prompts, identity = _load_prepared_identity()
        comparison = asyncio.run(_execute(loaded, prompts, identity))
        print(
            json.dumps(
                {
                    "status": comparison["status"],
                    "stop_reason": comparison["stop_reason"],
                    "output_root": OUTPUT_ROOT.relative_to(ROOT).as_posix(),
                    "plan_path": PLAN_PATH.relative_to(ROOT).as_posix(),
                    "arm_summaries": [
                        {
                            "arm": item["arm"],
                            "score_status": item["score_status"],
                            "classification": item["classification"],
                            "execution_outcome": item["execution_outcome"],
                            "token_usage": item["token_usage"],
                        }
                        for item in comparison["arm_summaries"]
                    ],
                    "variant_minus_default": comparison["variant_minus_default"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if comparison["status"] == "COMPLETE" else 2
    except Exception as exc:
        print(json.dumps({"status": "PRE_TRIAL_BLOCKED", "error": type(exc).__name__}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
