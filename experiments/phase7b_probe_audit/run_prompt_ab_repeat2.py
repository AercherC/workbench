"""按冻结顺序逐槽运行 HC02 两对提示对照，并保留可审计的部分结果。"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
for item in (ROOT, ROOT / "src"):
    if str(item) not in sys.path:
        sys.path.insert(0, str(item))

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
from evals.coding_capability_v1.runner import run_benchmark  # noqa: E402
from evals.kama_eval.agent.direct_subprocess import (  # noqa: E402
    DirectSubprocessAgentAdapter,
)
from evals.kama_eval.execution_diagnostics import (  # noqa: E402
    DIAGNOSTICS_SCHEMA_VERSION,
    summarize_diagnostics,
)

from kama_claude.core.config import get_config  # noqa: E402
from kama_claude.core.context import DEFAULT_AGENT_SYSTEM_PROMPT  # noqa: E402

RUN_ID = "phase7b-hc02-prompt-ab-repeat2-20260928"
OUTPUT_ROOT = ROOT / "eval_output" / RUN_ID
PLAN_PATH = HERE / "prompt_ab_plan_repeat2_20260928.json"
PREFLIGHT_PATH = HERE / "prompt_ab_preflight_repeat2_20260928.json"
AUDIT_PATH = HERE / "audit_traces_repeat2_20260928.json"
OFFLINE_PATH = HERE / "offline_wiring_repeat2_20260928.json"
REPORT_PATH = HERE / "prompt_ab_report_repeat2_20260928.md"
RUNNER_PATH = Path(__file__).resolve()
VARIANT_PATH = HERE / "prompt_variant.txt"
GRADER_PATH = ROOT / "evals/coding_capability_v1/grader.py"
PARENT_FREEZE_PATH = ROOT / "evals/coding_capability_v1/hc_v2_test_protocol_v2_freeze_manifest.json"
HC_V3_PLAN_PATH = ROOT / "evals/coding_capability_v1/hc_v2_test_protocol_v3_freeze_manifest.json"
REFERENCE_RUN_PATH = (
    ROOT / "eval_output/phase7b-r6-hc-v2-protocol-v3-HC02-20260927/HC02/run_manifest.json"
)

CASE_ID = "HC02"
MODEL = "deepseek-flash"
PROVIDER = "anthropic"
TOOL_PROFILE = "coding-no-subagent"
MAX_STEPS = 45
WALL_TIMEOUT_SECONDS = 240
MAX_MODEL_RESPONSES = 45
MAX_TOKENS_PER_TRIAL = 900_000
MAX_TOKENS_TOTAL = 3_600_000
ORACLE_RUNS = 5
ARM_SCHEDULE = ((1, "default"), (1, "variant"), (2, "variant"), (2, "default"))
RESOURCE_OUTCOMES = {"MODEL_CALL_LIMIT", "TOKEN_LIMIT"}
USAGE_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
)
MUTATION_TOOLS = {"edit", "write_file"}
PROBE_TOOLS = {"read_file", "list_dir", "glob", "grep"}


# 以排序紧凑 JSON 形成稳定身份摘要，避免键顺序制造无意义差异。
def _canonical_hash(payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


# 对方案、源代码与原始产物统一计算文件 SHA-256。
def _file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# 集中写入 UTF-8 JSON，保证清单在中断恢复时仍可直接解析。
def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


# 读取 UTF-8 JSON，并兼容 Windows 工具偶尔写入的 BOM。
def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


# 从诊断记录构造四类 token、响应数和是否仍有未结算请求。
def _usage_from_diagnostics(path: Path, score_status: str | None = None) -> dict[str, Any]:
    summary = summarize_diagnostics(path)
    raw = summary["token_usage"]
    usage: dict[str, Any] = {
        **{field: int(raw[field]) for field in USAGE_FIELDS},
        "provider_response_count": int(raw["provider_response_count"]),
        "pending_provider_response": raw["pending_provider_response"],
        "token_usage_complete": bool(raw["token_usage_complete"]),
    }
    usage["total_tokens_including_cache"] = sum(usage[field] for field in USAGE_FIELDS)
    if score_status is not None:
        usage["score_status"] = score_status
    usage["schema_version"] = DIAGNOSTICS_SCHEMA_VERSION
    return usage


# 判断有限 bash 命令类别；清单只存类别和不可逆指纹，不复制命令正文。
def _bash_category(command: object) -> tuple[str, str | None]:
    if not isinstance(command, str):
        return "unknown", None
    lowered = command.lower()
    if any(word in lowered for word in ("pytest", "unittest", "ruff", "mypy", "test ")):
        category = "test"
    elif any(word in lowered for word in ("git status", "git diff", "git log", "git show")):
        category = "vcs_inspection"
    elif any(word in lowered for word in (">", "tee ", "mv ", "cp ", "rm ", "mkdir ", "sed -i")):
        category = "write_or_process"
    elif any(
        word in lowered for word in ("grep ", "find ", "ls ", "head ", "tail ", "cat ", "pwd")
    ):
        category = "repository_probe"
    elif any(word in lowered for word in ("python", "pip ", "uv ")):
        category = "python"
    else:
        category = "other"
    return category, hashlib.sha256(command.encode("utf-8")).hexdigest()[:16]


# 只从事件次序提取首个显式 edit/write、其前 token 与改后成功测试。
def _trace_summary(events: list[dict[str, Any]]) -> dict[str, Any]:
    terminals = {
        str(row.get("tool_use_id")): row
        for row in events
        if row.get("type") in {"tool.call_finished", "tool.call_failed"}
    }
    current_step: int | None = None
    actions: list[dict[str, Any]] = []
    first_edit_index: int | None = None
    for index, row in enumerate(events):
        if row.get("type") == "step.started":
            current_step = row.get("step") if isinstance(row.get("step"), int) else current_step
        if row.get("type") != "tool.call_started":
            continue
        tool = row.get("tool_name")
        params = row.get("params") if isinstance(row.get("params"), dict) else {}
        category = "repository_probe" if tool in PROBE_TOOLS else "tool"
        fingerprint = None
        target = None
        if tool == "bash":
            category, fingerprint = _bash_category(params.get("command"))
        elif tool == "read_file":
            path = params.get("path")
            target = Path(path).name if isinstance(path, str) else None
        terminal = terminals.get(str(row.get("tool_use_id")))
        if tool in MUTATION_TOOLS and first_edit_index is None:
            first_edit_index = index
        actions.append(
            {
                "event_index": index + 1,
                "step": current_step,
                "tool": tool,
                "category": category,
                "target_basename": target,
                "command_fingerprint": fingerprint,
                "completed": terminal is not None,
                "exit_code": terminal.get("exit_code") if terminal else None,
            }
        )

    usage_before_edit = {field: 0 for field in USAGE_FIELDS}
    responses_before_edit = 0
    if first_edit_index is not None:
        for row in events[:first_edit_index]:
            if row.get("type") != "llm.usage":
                continue
            responses_before_edit += 1
            for field in USAGE_FIELDS:
                event_field = {
                    "cache_read_tokens": "cache_read_input_tokens",
                    "cache_creation_tokens": "cache_creation_input_tokens",
                }.get(field, field)
                usage_before_edit[field] += int(row.get(event_field, 0) or 0)
    local_checks = [
        item
        for item in actions
        if first_edit_index is not None
        and item["event_index"] > first_edit_index + 1
        and item["category"] == "test"
        and item["exit_code"] == 0
    ]
    return {
        "tool_actions": actions,
        "external_probe_count": sum(
            item["category"] in {"repository_probe", "vcs_inspection"} for item in actions
        ),
        "first_edit_event_index": first_edit_index + 1 if first_edit_index is not None else None,
        "provider_responses_before_first_edit": responses_before_edit,
        "tokens_before_first_edit": sum(usage_before_edit.values()),
        "usage_components_before_first_edit": usage_before_edit,
        "successful_local_tests_after_first_edit": local_checks,
    }


# 从一个刚完成或刚中断的真实 trial 读取证据，并核对实验身份与提示记录。
def _inspect_trial(
    *,
    pair: int,
    arm: str,
    arm_dir: Path,
    identity: dict[str, Any],
) -> dict[str, Any]:
    trial_root = arm_dir / CASE_ID / "trial-1"
    run_manifest_path = arm_dir / "run_manifest.json"
    required = (
        run_manifest_path,
        trial_root / "trial_manifest.json",
        trial_root / "agent_result.json",
        trial_root / "result.json",
        trial_root / "grader.json",
        trial_root / "patch.diff",
        trial_root / "execution_diagnostics.jsonl",
    )
    missing = [path for path in required if not path.is_file()]
    if missing:
        raise RuntimeError(
            f"trial artifact missing: {[p.relative_to(ROOT).as_posix() for p in missing]}"
        )

    run_manifest = _read_json(run_manifest_path)
    trial_manifest = _read_json(trial_root / "trial_manifest.json")
    runtime_manifest_path = trial_root / "manifest.json"
    runtime_manifest = (
        _read_json(runtime_manifest_path) if runtime_manifest_path.is_file() else None
    )
    agent_result = _read_json(trial_root / "agent_result.json")
    result = _read_json(trial_root / "result.json")
    if runtime_manifest is None and result.get("classification") != "INFRA_ABORT":
        raise RuntimeError("completed trial is missing the AgentRunArtifact manifest")
    trial_identity = {
        "model": run_manifest.get("model"),
        "provider": run_manifest.get("provider"),
        "runtime_baseline_hash": run_manifest.get("runtime_baseline_hash"),
        "evaluation_protocol_hash": run_manifest.get("evaluation_protocol_hash"),
        "tool_profile": run_manifest.get("tool_profile"),
        "max_steps": run_manifest.get("budget", {}).get("max_steps", {}).get(CASE_ID),
        "wall_timeout_seconds": run_manifest.get("budget", {})
        .get("wall_timeout_seconds", {})
        .get(CASE_ID),
        "max_model_responses": run_manifest.get("budget", {}).get("max_model_responses"),
        "max_tokens_including_cache": run_manifest.get("budget", {}).get(
            "max_tokens_including_cache"
        ),
    }
    expected_budget = {
        "model": MODEL,
        "provider": PROVIDER,
        "runtime_baseline_hash": identity["runtime_baseline_hash"],
        "evaluation_protocol_hash": identity["evaluation_protocol_hash"],
        "tool_profile": TOOL_PROFILE,
        "max_steps": MAX_STEPS,
        "wall_timeout_seconds": WALL_TIMEOUT_SECONDS,
        "max_model_responses": MAX_MODEL_RESPONSES,
        "max_tokens_including_cache": MAX_TOKENS_PER_TRIAL,
    }
    for key, expected in expected_budget.items():
        if trial_identity.get(key) != expected:
            raise RuntimeError(f"trial {key} differs from its frozen identity")
    case_entry = next(
        (row for row in run_manifest.get("cases", []) if row.get("case_id") == CASE_ID),
        {},
    )
    if (
        case_entry.get("hash") != identity["case_hash"]
        or trial_manifest.get("case_hash") != identity["case_hash"]
        or trial_manifest.get("runtime_baseline_hash") != identity["runtime_baseline_hash"]
        or trial_manifest.get("evaluation_protocol_hash") != identity["evaluation_protocol_hash"]
        or trial_manifest.get("max_steps") != MAX_STEPS
        or trial_manifest.get("timeout") != WALL_TIMEOUT_SECONDS
        or trial_manifest.get("model_budget_policy")
        != {
            "max_model_responses": MAX_MODEL_RESPONSES,
            "max_tokens_including_cache": MAX_TOKENS_PER_TRIAL,
        }
        or (
            runtime_manifest is not None
            and (
                runtime_manifest.get("runtime", {}).get("model") != MODEL
                or runtime_manifest.get("runtime", {}).get("case_id") != CASE_ID
            )
        )
        or result.get("case_id") != CASE_ID
        or result.get("trial_id") != "trial-1"
        or len(agent_result.get("run_ids", [])) > 1
    ):
        raise RuntimeError("trial case/runtime identity differs from the prepared plan")

    diagnostic_path = trial_root / "execution_diagnostics.jsonl"
    diagnostics = [
        json.loads(line)
        for line in diagnostic_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    prompt_rows = [row for row in diagnostics if row.get("record_type") == "prompt_evidence"]
    run_ids = agent_result.get("run_ids", [])
    evidence_run_ids = {row.get("run_id") for row in prompt_rows}
    if len(evidence_run_ids) != 1 or (run_ids and next(iter(evidence_run_ids)) != run_ids[0]):
        raise RuntimeError("per-request prompt evidence does not identify one HC02 run")
    expected_prompt_hash = identity["prompt_hashes"][arm]
    expected_appendix_hash = identity["appendix_sha256"]
    expected_appendix = arm == "variant"
    if not prompt_rows or any(
        row.get("experiment_id") != RUN_ID
        or row.get("arm") != arm
        or row.get("run_id") not in evidence_run_ids
        or not isinstance(row.get("step"), int)
        or row.get("system_prompt_sha256") is None
        or row.get("pre_registered_prompt_sha256") != expected_prompt_hash
        or row.get("registered_prompt_present") is not True
        or row.get("pre_registered_appendix_sha256") != expected_appendix_hash
        or row.get("appendix_present") is not expected_appendix
        or any(key in row for key in ("system", "prompt", "registered_prompt", "appendix_text"))
        for row in prompt_rows
    ):
        raise RuntimeError(
            "per-request system prompt evidence failed the registered identity check"
        )

    event_paths = sorted((trial_root / "runs").glob("*/events.jsonl"))
    if len(event_paths) > 1:
        raise RuntimeError("HC02 trial produced more than one raw run event stream")
    event_path = event_paths[0] if event_paths else trial_root / "partial_events.jsonl"
    if not event_path.is_file():
        raise RuntimeError("trial is missing both raw events and the safe partial event archive")
    events = [
        json.loads(line)
        for line in event_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    usage = _usage_from_diagnostics(diagnostic_path, result.get("score_status"))
    # 每臂都保留标准用量表；它与 NOT_SCORED 分类分开表达。
    _write_json(trial_root / "token_usage.json", usage)
    if event_paths:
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
        if len(event_usage) != usage["provider_response_count"] or any(
            event_totals[field] != usage[field] for field in USAGE_FIELDS
        ):
            raise RuntimeError("raw run events and safe token diagnostics disagree")

    score_status = result.get("score_status")
    outcome = result.get("execution_outcome")
    classification = result.get("classification")
    if score_status not in {"SCORED", "NOT_SCORED"}:
        raise RuntimeError("trial score status is missing or invalid")
    if not usage["token_usage_complete"]:
        raise RuntimeError("provider usage is incomplete; stop before another launch")
    if score_status == "NOT_SCORED" and outcome not in RESOURCE_OUTCOMES:
        raise RuntimeError("NOT_SCORED was not caused by a permitted resource limit")
    trace = _trace_summary(events)
    elapsed = result.get("metrics", {}).get("elapsed_seconds")
    raw_paths = {
        "run_manifest": run_manifest_path,
        "trial_manifest": trial_root / "trial_manifest.json",
        "agent_result": trial_root / "agent_result.json",
        "result": trial_root / "result.json",
        "events": event_path,
        "grader": trial_root / "grader.json",
        "patch": trial_root / "patch.diff",
        "usage": trial_root / "token_usage.json",
        "diagnostics": diagnostic_path,
    }
    if runtime_manifest_path.is_file():
        raw_paths["manifest"] = runtime_manifest_path
    return {
        "pair": pair,
        "arm": arm,
        "case_hash": identity["case_hash"],
        "grader_source_sha256": identity["grader_source_sha256"],
        "runtime_baseline_hash": identity["runtime_baseline_hash"],
        "evaluation_protocol_hash": identity["evaluation_protocol_hash"],
        "prompt_sha256": expected_prompt_hash,
        "appendix_sha256": expected_appendix_hash,
        "prompt_evidence": {
            "provider_requests": len(prompt_rows),
            "registered_prompt_present_count": sum(
                row["registered_prompt_present"] is True for row in prompt_rows
            ),
            "appendix_present_count": sum(row["appendix_present"] is True for row in prompt_rows),
            "actual_system_prompt_sha256": [row["system_prompt_sha256"] for row in prompt_rows],
            "raw_prompt_persisted": False,
        },
        "model": MODEL,
        "provider": PROVIDER,
        "score_status": score_status,
        "classification": classification,
        "execution_outcome": outcome,
        "scored_full": score_status == "SCORED" and classification == "FULL",
        "token_usage": usage,
        "wall_time_seconds": elapsed,
        "trace": trace,
        "raw_event_line_count": len(events),
        "raw_event_sha256": _file_hash(event_path),
        "raw_artifact_sha256": {key: _file_hash(path) for key, path in raw_paths.items()},
        "paths": {key: path.relative_to(ROOT).as_posix() for key, path in raw_paths.items()},
        "grader": result.get("grader"),
        "score_reason": result.get("score_reason"),
    }


# 汇总已落盘启动槽；正在执行的 trial 用已知小计并显式标成不完整。
def _refresh_total_usage(state: dict[str, Any]) -> None:
    totals = {field: 0 for field in USAGE_FIELDS}
    response_count = 0
    complete = True
    pending = False
    for trial in state["trials"]:
        usage = trial.get("usage", {})
        for field in USAGE_FIELDS:
            totals[field] += int(usage.get(field, 0) or 0)
        response_count += int(usage.get("provider_response_count", 0) or 0)
        complete = complete and usage.get("token_usage_complete") is True
        pending = pending or usage.get("pending_provider_response") is True
    state["usage"] = {
        **totals,
        "provider_response_count": response_count,
        "total_tokens_including_cache": sum(totals.values()),
        "pending_provider_response": pending,
        "token_usage_complete": complete and not pending,
    }


# 将本批已完成 pair 做差值；未评分能力结果不会被映射成 FULL 成功。
def _comparison(state: dict[str, Any], identity: dict[str, Any]) -> dict[str, Any]:
    pairs: list[dict[str, Any]] = []
    for pair in (1, 2):
        rows = [
            row
            for row in state["trials"]
            if row.get("pair") == pair and row.get("launch_state") == "VALIDATED"
        ]
        by_arm = {row["arm"]: row.get("summary", {}) for row in rows}
        complete = set(by_arm) == {"default", "variant"}
        deltas: dict[str, Any] = {}
        if complete:
            default = by_arm["default"]
            variant = by_arm["variant"]
            metrics = (*USAGE_FIELDS, "total_tokens_including_cache", "provider_response_count")
            for key in metrics:
                deltas[key] = variant["token_usage"][key] - default["token_usage"][key]
            left_wall = default.get("wall_time_seconds")
            right_wall = variant.get("wall_time_seconds")
            deltas["wall_time_seconds"] = (
                right_wall - left_wall
                if isinstance(left_wall, (int, float)) and isinstance(right_wall, (int, float))
                else None
            )
            deltas["scored_full_binary"] = (
                int(variant["scored_full"]) - int(default["scored_full"])
                if default["score_status"] == variant["score_status"] == "SCORED"
                else None
            )
        pairs.append(
            {
                "pair": pair,
                "complete": complete,
                "capability_comparable": bool(
                    complete
                    and by_arm["default"].get("score_status") == "SCORED"
                    and by_arm["variant"].get("score_status") == "SCORED"
                ),
                "arms": by_arm,
                "variant_minus_default": deltas,
            }
        )
    validated_count = sum(row.get("launch_state") == "VALIDATED" for row in state["trials"])
    status = (
        "COMPLETE_DIRECTIONAL_ONLY"
        if validated_count == 4
        else (
            "PAIR_1_COMPLETE_DIRECTIONAL_ONLY"
            if pairs[0]["complete"]
            else "INCOMPLETE_UNCOMPARABLE"
        )
    )
    return {
        "schema_version": 1,
        "experiment_id": RUN_ID,
        "status": status,
        "stop_reason": state.get("stop_reason"),
        "launched_trial_count": state["launched_trial_count"],
        "usage": state["usage"],
        "max_tokens_total_including_cache": MAX_TOKENS_TOTAL,
        "identity": {
            key: identity[key]
            for key in (
                "case_hash",
                "grader_source_sha256",
                "runtime_baseline_hash",
                "evaluation_protocol_hash",
                "plan_file_sha256",
                "plan_fingerprint_sha256",
            )
        },
        "pairs": pairs,
        "trials": state["trials"],
        "interpretation_boundary": (
            "最多两对 fresh trials，仅作方向性/重复性证据，不报告统计显著性；"
            "NOT_SCORED 资源结果可比较用量，但不计作能力成功。"
            "含缓存 token 是评测预算口径，不是账单金额。"
        ),
    }


# 从机器清单生成紧凑报告，保留停止原因、两对完成状态和部分用量事实。
def _write_report(state: dict[str, Any], comparison: dict[str, Any]) -> None:
    lines = [
        "# Phase 7B HC02 提示 A/B 复核报告",
        "",
        f"- 实验身份：`{RUN_ID}`",
        f"- 已启动：{state['launched_trial_count']} / 4",
        (
            f"- 当前状态：`{state['status']}`；停止原因："
            f"`{state.get('stop_reason') or '继续等待下一启动槽'}`"
        ),
        f"- 总 token：{state['usage']['total_tokens_including_cache']}（含缓存，评测预算口径）",
        (
            f"- 用量完整：`{state['usage']['token_usage_complete']}`；在途请求："
            f"`{state['usage']['pending_provider_response']}`"
        ),
        f"- Case SHA-256：`{state['identity']['case_hash']}`",
        f"- Grader SHA-256：`{state['identity']['grader_source_sha256']}`",
        f"- Runtime 冻结 SHA-256：`{state['identity']['runtime_baseline_hash']}`",
        f"- 本批 evaluator protocol SHA-256：`{state['identity']['evaluation_protocol_hash']}`",
        "",
        "## 启动结果",
        "",
        (
            "| Pair | Arm | 启动状态 | 评分/执行 | input/output/cache-read/cache-create | "
            "含缓存总量 | 响应 | 用量完整 | 提示证据 | 首次 edit 前 tokens | 外部探查 | "
            "改后成功测试 | 墙钟秒 |"
        ),
        "|---:|---|---|---|---:|---:|---:|---|---:|---:|---:|---:|---:|",
    ]
    for row in state["trials"]:
        summary = row.get("summary", {})
        usage = row.get("usage", {})
        evidence = summary.get("prompt_evidence", {})
        trace = summary.get("trace", {})
        parts = ",".join(str(usage.get(field, 0)) for field in USAGE_FIELDS)
        outcome = summary.get(
            "classification",
            row.get("classification", row.get("execution_outcome", "PENDING")),
        )
        lines.append(
            f"| {row['pair']} | {row['arm']} | `{row['launch_state']}` | "
            f"{outcome}/{summary.get('execution_outcome', 'PENDING')} | {parts} | "
            f"{usage.get('total_tokens_including_cache', 0)} | "
            f"{usage.get('provider_response_count', 0)} | "
            f"`{usage.get('token_usage_complete', False)}` | "
            f"{evidence.get('provider_requests', 0)} "
            f"（附加段 {evidence.get('appendix_present_count', 0)}） | "
            f"{trace.get('tokens_before_first_edit', '—')} | "
            f"{trace.get('external_probe_count', '—')} | "
            f"{len(trace.get('successful_local_tests_after_first_edit', []))} | "
            f"{summary.get('wall_time_seconds', '—')} |"
        )
    lines.extend(
        [
            "",
            "## Pair 对比",
            "",
        ]
    )
    for pair in comparison["pairs"]:
        if not pair["complete"]:
            lines.append(f"- Pair {pair['pair']}：未形成完整双臂，当前证据不可比较。")
            continue
        default = pair["arms"]["default"]
        variant = pair["arms"]["variant"]
        delta = pair["variant_minus_default"]
        lines.append(
            f"- Pair {pair['pair']}："
            f"default `{default['classification']}/{default['score_status']}`，"
            f"variant `{variant['classification']}/{variant['score_status']}`；"
            f"variant-default 含缓存 token `{delta['total_tokens_including_cache']}`，"
            f"FULL 差值 `{delta['scored_full_binary']}`。"
        )
    lines.extend(
        [
            "",
            "## 解释边界",
            "",
            (
                "最多两对运行只支持方向性和重复性观察；不报告统计显著性。探查价值需结合读取目标、"
                "发现内容和后续决策判断，不能用工具名计数替代。NOT_SCORED 不是能力成功，"
                "含缓存 token 也不是账单金额。"
            ),
            "",
            "## 产物",
            "",
            f"- 计划：`{PLAN_PATH.relative_to(ROOT).as_posix()}`",
            f"- 预检：`{PREFLIGHT_PATH.relative_to(ROOT).as_posix()}`",
            f"- 清单：`eval_output/{OUTPUT_ROOT.name}/experiment_run_manifest.json`",
            f"- 比较：`{(OUTPUT_ROOT / 'comparison.json').relative_to(ROOT).as_posix()}`",
            "",
        ]
    )
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


# 校验旧 freeze、六轨迹审计、零 API 接线、HC02 原题与当前模型配置。
def _prepare() -> dict[str, Any]:
    if (
        OUTPUT_ROOT.exists()
        or PLAN_PATH.exists()
        or PREFLIGHT_PATH.exists()
        or REPORT_PATH.exists()
    ):
        raise RuntimeError("repeat2 output already exists; refusing to reuse or overwrite it")
    if not AUDIT_PATH.is_file() or not OFFLINE_PATH.is_file():
        raise RuntimeError("new six-trace audit and zero-API wiring result are required")
    audit = _read_json(AUDIT_PATH)
    if len(audit.get("trials", [])) != 6 or any(
        not row.get("cross_checks") or not all(row["cross_checks"].values())
        for row in audit["trials"]
    ):
        raise RuntimeError("six-trace audit did not pass all cross-checks")
    offline = _read_json(OFFLINE_PATH)
    if (
        offline.get("status") != "PASS"
        or offline.get("real_api_called") is not False
        or offline.get("formal_worker_default_arm", {}).get("status") != "PASS"
        or offline.get("formal_worker_variant_arm", {}).get("status") != "PASS"
        or offline.get("cross_process_checkpoint_recovery", {}).get("status") != "PASS"
        or offline.get("partial_timeout_archive", {}).get("status") != "PASS"
    ):
        raise RuntimeError("zero-API wiring/timeout archive acceptance did not pass")

    parent_freeze = _read_json(PARENT_FREEZE_PATH)
    hc_v3_plan = _read_json(HC_V3_PLAN_PATH)
    loaded = next(
        (item for item in discover_hc_v2_test_cases() if item.case.case_id == CASE_ID),
        None,
    )
    if loaded is None:
        raise RuntimeError("frozen HC02 source case was not found")
    expected_case_hash = next(
        row["case_hash"]
        for row in hc_v3_plan["batch_selection"]["cases"]
        if row.get("case_id") == CASE_ID
    )
    freeze_case_hash = next(
        row["case_hash"] for row in parent_freeze["cases"] if row.get("case_id") == CASE_ID
    )
    if case_hash(loaded) != expected_case_hash or expected_case_hash != freeze_case_hash:
        raise RuntimeError("HC02 source case hash differs from both frozen manifests")
    if CODING_TOOLS != parent_freeze.get("tool_whitelist"):
        raise RuntimeError("coding tool whitelist differs from the frozen HC02 setup")

    config = get_config()
    configured_provider = os.environ.get("KAMA_LLM_PROVIDER", PROVIDER).lower()
    credential_present = bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
    reference = _read_json(REFERENCE_RUN_PATH)
    if (
        config.llm.default_model != MODEL
        or configured_provider != PROVIDER
        or reference.get("model") != MODEL
        or reference.get("provider") != PROVIDER
        or reference.get("tool_profile") != TOOL_PROFILE
        or not credential_present
    ):
        raise RuntimeError(
            "model/provider/tool profile or provider credential presence is not ready"
        )

    preflight = validate_case(loaded, oracle_runs=ORACLE_RUNS)
    _write_json(
        PREFLIGHT_PATH,
        {
            **preflight.model_dump(),
            "case_hash": case_hash(loaded),
            "grader_source_sha256": _file_hash(GRADER_PATH),
            "runtime_baseline_hash": runtime_baseline_hash(ROOT),
            "evaluation_protocol_hash": evaluation_protocol_hash(ROOT),
        },
    )
    if not preflight.valid or preflight.oracle_runs_passed != ORACLE_RUNS:
        raise RuntimeError("HC02 validate_case(oracle_runs=5) did not pass")

    appendix_text = VARIANT_PATH.read_text(encoding="utf-8").strip()
    prompts = {
        "default": DEFAULT_AGENT_SYSTEM_PROMPT,
        "variant": DEFAULT_AGENT_SYSTEM_PROMPT + "\n\n" + appendix_text,
    }
    runtime_hash = runtime_baseline_hash(ROOT)
    prior_runtime_hash = parent_freeze["runtime_baseline_hash"]
    if runtime_hash != prior_runtime_hash:
        raise RuntimeError("current Agent Runtime differs from the frozen HC02 runtime")
    protocol_hash = evaluation_protocol_hash(ROOT)
    grader_hash = _file_hash(GRADER_PATH)
    appendix_hash = hashlib.sha256(appendix_text.encode("utf-8")).hexdigest()
    plan_core: dict[str, Any] = {
        "schema_version": 2,
        "experiment_id": RUN_ID,
        "prepared_at": datetime.now(UTC).isoformat(),
        "question": (
            "HC02 同题、同 grader/runtime 与工具配置下，工作区优先附加提示是否改变 "
            "FULL 完成与执行代价？"
        ),
        "design": (
            "two paired fresh trials; pair 1 default→variant, pair 2 variant→default; "
            "directional evidence only"
        ),
        "case": {
            "case_id": CASE_ID,
            "source_case_hash": case_hash(loaded),
            "source_limits": {
                "max_steps": loaded.case.max_steps,
                "wall_timeout_seconds": loaded.case.timeout,
            },
            "case_hash_algorithm": "SHA-256 sorted relative path + NUL + bytes; exclude v2 caches",
        },
        "arms": {
            arm: {
                "registered_prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                "appendix_sha256": appendix_hash,
                "prompt_source": (
                    "DEFAULT_AGENT_SYSTEM_PROMPT"
                    if arm == "default"
                    else "DEFAULT_AGENT_SYSTEM_PROMPT + prompt_variant.txt"
                ),
            }
            for arm, prompt in prompts.items()
        },
        "identity": {
            "model": MODEL,
            "provider": PROVIDER,
            "provider_credential_variable": "ANTHROPIC_API_KEY",
            "credential_present": credential_present,
            "tool_profile": TOOL_PROFILE,
            "tool_whitelist": CODING_TOOLS,
            "single_agent": True,
            "grader_source": GRADER_PATH.relative_to(ROOT).as_posix(),
            "grader_source_sha256": grader_hash,
            "runtime_baseline_hash": runtime_hash,
            "prior_frozen_runtime_hash": prior_runtime_hash,
            "evaluation_protocol_hash": protocol_hash,
            "prior_frozen_protocol_hash": parent_freeze["evaluation_protocol_hash"],
            "protocol_identity_note": (
                "当前 evaluator protocol 与此前 HC02 freeze 分开记录；"
                "Agent Runtime hash 单独保持不变。"
            ),
            "runner_source": RUNNER_PATH.relative_to(ROOT).as_posix(),
            "runner_sha256": _file_hash(RUNNER_PATH),
        },
        "budget": {
            "pair_order": [
                {"pair": 1, "arms": ["default", "variant"]},
                {"pair": 2, "arms": ["variant", "default"]},
            ],
            "max_trial_launches_total": 4,
            "max_trials_per_arm": 2,
            "max_steps_per_trial": MAX_STEPS,
            "wall_timeout_seconds_per_trial": WALL_TIMEOUT_SECONDS,
            "max_model_responses_per_trial": MAX_MODEL_RESPONSES,
            "max_tokens_per_trial_including_cache": MAX_TOKENS_PER_TRIAL,
            "max_tokens_total_including_cache": MAX_TOKENS_TOTAL,
            "check_boundary": "每个完整 provider response 后、下个请求前",
            "single_in_flight_response_may_cross_token_cap": True,
            "global_budget_launch_rule": (
                "仅当剩余总预算仍足以支付一个完整 900000-token 槽时启动；各臂限额不降档。"
            ),
            "oracle_runs_per_case": ORACLE_RUNS,
        },
        "stopping_rules": [
            "每次启动前先持久化消耗槽；已有 LAUNCHING 槽表示进程中断，禁止重放。",
            (
                "pair 1 顺序 default→variant；仅两臂身份、用量和原始产物完整且无 infra abort，"
                "才允许 pair 2。"
            ),
            "pair 2 顺序 variant→default；每个 arm 使用 fresh fixture，最多四次启动。",
            (
                "identity mismatch、usage incomplete、missing raw artifact、infra abort "
                "或非资源 NOT_SCORED 后停止。"
            ),
            (
                "完整用量的 MODEL_CALL_LIMIT/TOKEN_LIMIT 可保留为资源结果；"
                "不重试、不续跑、不运行 HC08。"
            ),
            "两对结果仅作方向性/重复性证据，不报告统计显著性。",
        ],
        "offline_evidence": {
            "six_trace_audit_path": AUDIT_PATH.relative_to(ROOT).as_posix(),
            "six_trace_audit_sha256": _file_hash(AUDIT_PATH),
            "zero_api_wiring_path": OFFLINE_PATH.relative_to(ROOT).as_posix(),
            "zero_api_wiring_sha256": _file_hash(OFFLINE_PATH),
            "real_api_called": False,
        },
        "preflight": _read_json(PREFLIGHT_PATH),
        "preflight_sha256": _file_hash(PREFLIGHT_PATH),
        "plan_hash_algorithm": "sha256(canonical UTF-8 JSON; sorted keys, compact separators)",
    }
    fingerprint = _canonical_hash(plan_core)
    plan = {**plan_core, "plan_fingerprint_sha256": fingerprint}
    _write_json(PLAN_PATH, plan)
    identity = {
        "experiment_id": RUN_ID,
        "output_root": OUTPUT_ROOT.relative_to(ROOT).as_posix(),
        "plan_path": PLAN_PATH.relative_to(ROOT).as_posix(),
        "plan_file_sha256": _file_hash(PLAN_PATH),
        "plan_fingerprint_sha256": fingerprint,
        "case_hash": case_hash(loaded),
        "grader_source_sha256": grader_hash,
        "runtime_baseline_hash": runtime_hash,
        "prior_frozen_runtime_hash": prior_runtime_hash,
        "evaluation_protocol_hash": protocol_hash,
        "prior_frozen_protocol_hash": parent_freeze["evaluation_protocol_hash"],
        "runner_sha256": _file_hash(RUNNER_PATH),
        "model": MODEL,
        "provider": PROVIDER,
        "appendix_sha256": appendix_hash,
        "prompt_hashes": {
            arm: hashlib.sha256(prompt.encode("utf-8")).hexdigest()
            for arm, prompt in prompts.items()
        },
    }
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=False)
    identity_path = OUTPUT_ROOT / "experiment_identity.json"
    _write_json(identity_path, identity)
    state = {
        "experiment_id": RUN_ID,
        "status": "PREPARED",
        "stop_reason": None,
        "max_trial_launches": 4,
        "launched_trial_count": 0,
        "arm_schedule": [{"pair": pair, "arm": arm} for pair, arm in ARM_SCHEDULE],
        "current_launch": None,
        "trials": [],
        "usage": {
            **{field: 0 for field in USAGE_FIELDS},
            "provider_response_count": 0,
            "total_tokens_including_cache": 0,
            "pending_provider_response": False,
            "token_usage_complete": True,
        },
        "max_tokens_total_including_cache": MAX_TOKENS_TOTAL,
        "identity": identity,
        "identity_file_sha256": _file_hash(identity_path),
    }
    _persist(state, identity)
    return state


# 写入总清单、比较 JSON 与人读报告，保证每次启动都有中断可读状态。
def _persist(state: dict[str, Any], identity: dict[str, Any]) -> None:
    _refresh_total_usage(state)
    _write_json(OUTPUT_ROOT / "experiment_run_manifest.json", state)
    comparison = _comparison(state, identity)
    _write_json(OUTPUT_ROOT / "comparison.json", comparison)
    if PLAN_PATH.is_file():
        _write_report(state, comparison)


# 核对冻结的计划和当前源资产；任何漂移都阻止新的真实请求。
def _load_prepared() -> tuple[
    LoadedCapabilityCase, dict[str, str], str, dict[str, Any], dict[str, Any]
]:
    if not PLAN_PATH.is_file() or not PREFLIGHT_PATH.is_file() or not OUTPUT_ROOT.is_dir():
        raise RuntimeError("prepared repeat2 plan and preflight are required")
    plan = _read_json(PLAN_PATH)
    identity = _read_json(OUTPUT_ROOT / "experiment_identity.json")
    state = _read_json(OUTPUT_ROOT / "experiment_run_manifest.json")
    plan_body = {key: value for key, value in plan.items() if key != "plan_fingerprint_sha256"}
    if (
        _file_hash(PLAN_PATH) != identity.get("plan_file_sha256")
        or _canonical_hash(plan_body) != plan.get("plan_fingerprint_sha256")
        or plan.get("plan_fingerprint_sha256") != identity.get("plan_fingerprint_sha256")
        or _file_hash(OUTPUT_ROOT / "experiment_identity.json") != state.get("identity_file_sha256")
        or identity.get("runner_sha256") != _file_hash(RUNNER_PATH)
        or _file_hash(PREFLIGHT_PATH) != plan.get("preflight_sha256")
    ):
        raise RuntimeError("prepared experiment identity or preflight changed")
    for key, path in (
        ("six_trace_audit_sha256", AUDIT_PATH),
        ("zero_api_wiring_sha256", OFFLINE_PATH),
    ):
        if _file_hash(path) != plan["offline_evidence"][key]:
            raise RuntimeError(f"offline evidence changed after freeze: {key}")
    loaded = next(
        (item for item in discover_hc_v2_test_cases() if item.case.case_id == CASE_ID),
        None,
    )
    if loaded is None or case_hash(loaded) != identity["case_hash"]:
        raise RuntimeError("frozen HC02 source case changed")
    if (
        _file_hash(GRADER_PATH) != identity["grader_source_sha256"]
        or runtime_baseline_hash(ROOT) != identity["runtime_baseline_hash"]
        or evaluation_protocol_hash(ROOT) != identity["evaluation_protocol_hash"]
    ):
        raise RuntimeError("grader, runtime, or evaluator protocol changed after freeze")
    config = get_config()
    if (
        config.llm.default_model != MODEL
        or os.environ.get("KAMA_LLM_PROVIDER", PROVIDER).lower() != PROVIDER
        or not os.environ.get("ANTHROPIC_API_KEY", "").strip()
    ):
        raise RuntimeError("model/provider or provider credential presence changed after freeze")
    appendix_text = VARIANT_PATH.read_text(encoding="utf-8").strip()
    prompts = {
        "default": DEFAULT_AGENT_SYSTEM_PROMPT,
        "variant": DEFAULT_AGENT_SYSTEM_PROMPT + "\n\n" + appendix_text,
    }
    if hashlib.sha256(appendix_text.encode("utf-8")).hexdigest() != identity[
        "appendix_sha256"
    ] or any(
        hashlib.sha256(prompt.encode("utf-8")).hexdigest() != identity["prompt_hashes"][arm]
        for arm, prompt in prompts.items()
    ):
        raise RuntimeError("registered prompt bytes changed after freeze")
    return loaded, prompts, appendix_text, identity, state


# 只运行排程中的下一个臂；启动槽先落盘，异常后不能被重放。
async def _launch_next() -> dict[str, Any]:
    loaded, prompts, appendix_text, identity, state = _load_prepared()
    if state.get("status") in {"STOPPED", "COMPLETE"}:
        raise RuntimeError("experiment is terminal; refusing another launch")
    if state.get("current_launch") is not None:
        raise RuntimeError("a prior LAUNCHING slot is unresolved; refusing replay")
    index = len(state["trials"])
    if index >= len(ARM_SCHEDULE):
        state["status"] = "COMPLETE"
        state["stop_reason"] = "FOUR_TRIALS_VALIDATED"
        state["completed_at"] = datetime.now(UTC).isoformat()
        _persist(state, identity)
        return state
    pair, arm = ARM_SCHEDULE[index]
    if pair == 2:
        first_pair = [row for row in state["trials"] if row.get("pair") == 1]
        if len(first_pair) != 2 or any(
            row.get("launch_state") != "VALIDATED"
            or row.get("usage", {}).get("token_usage_complete") is not True
            or row.get("execution_outcome")
            in {"INFRA_ABORT", "TRIAL_WALL_TIMEOUT", "WORKER_ERROR", "HARNESS_ERROR"}
            for row in first_pair
        ):
            state["status"] = "STOPPED"
            state["stop_reason"] = "PAIR_1_NOT_ELIGIBLE_FOR_REPEAT"
            state["completed_at"] = datetime.now(UTC).isoformat()
            _persist(state, identity)
            return state
    _refresh_total_usage(state)
    remaining = MAX_TOKENS_TOTAL - state["usage"]["total_tokens_including_cache"]
    if remaining < MAX_TOKENS_PER_TRIAL:
        state["status"] = "STOPPED"
        state["stop_reason"] = "GLOBAL_BUDGET_CANNOT_FUND_FULL_ARM"
        state["completed_at"] = datetime.now(UTC).isoformat()
        _persist(state, identity)
        return state

    slot_id = f"pair-{pair:02d}-{arm}"
    arm_dir = OUTPUT_ROOT / slot_id
    if arm_dir.exists():
        state["status"] = "STOPPED"
        state["stop_reason"] = "OUTPUT_SLOT_ALREADY_EXISTS"
        state["completed_at"] = datetime.now(UTC).isoformat()
        _persist(state, identity)
        return state
    row = {
        "slot_id": slot_id,
        "pair": pair,
        "arm": arm,
        "launch_state": "LAUNCHING",
        "launch_slot_consumed": True,
        "started_at": datetime.now(UTC).isoformat(),
        "effective_trial_token_cap": MAX_TOKENS_PER_TRIAL,
        "prompt_sha256": identity["prompt_hashes"][arm],
        "usage": {
            **{field: 0 for field in USAGE_FIELDS},
            "provider_response_count": 0,
            "total_tokens_including_cache": 0,
            "pending_provider_response": True,
            "token_usage_complete": False,
        },
    }
    state["status"] = "RUNNING"
    state["launched_trial_count"] += 1
    state["current_launch"] = slot_id
    state["trials"].append(row)
    _persist(state, identity)

    # 单次内存副本覆写执行预算；静态 case.yaml、fixture 和 grader 保持冻结原件。
    execution_case = loaded.case.model_copy(
        update={
            "max_steps": MAX_STEPS,
            "timeout": WALL_TIMEOUT_SECONDS,
            "provider_attempt_timeout_seconds": None,
            "provider_stream_idle_timeout_seconds": None,
        }
    )
    execution_loaded = dataclasses.replace(loaded, case=execution_case)
    adapter = DirectSubprocessAgentAdapter(
        tool_whitelist=list(CODING_TOOLS),
        max_model_responses=MAX_MODEL_RESPONSES,
        max_tokens_including_cache=MAX_TOKENS_PER_TRIAL,
        system_prompt_override=prompts[arm] if arm == "variant" else None,
        prompt_evidence={
            "experiment_id": RUN_ID,
            "arm": arm,
            "registered_prompt": prompts[arm],
            "appendix_text": appendix_text,
        },
    )
    try:
        _preflight, trials = await run_benchmark(
            [execution_loaded],
            adapter,
            arm_dir,
            representative_cases=set(),
            resume_from=None,
        )
        if len(trials) != 1:
            raise RuntimeError("run_benchmark did not return exactly one fresh trial")
        summary = _inspect_trial(
            pair=pair,
            arm=arm,
            arm_dir=arm_dir,
            identity=identity,
        )
        row.update(
            {
                "launch_state": "VALIDATED",
                "finished_at": datetime.now(UTC).isoformat(),
                "score_status": summary["score_status"],
                "classification": summary["classification"],
                "execution_outcome": summary["execution_outcome"],
                "usage": summary["token_usage"],
                "summary": summary,
            }
        )
        state["current_launch"] = None
        state["status"] = "READY"
        if (
            summary["score_status"] == "NOT_SCORED"
            and summary["execution_outcome"] not in RESOURCE_OUTCOMES
        ):
            state["status"] = "STOPPED"
            state["stop_reason"] = "NON_RESOURCE_NOT_SCORED"
        elif summary["execution_outcome"] in {
            "INFRA_ABORT",
            "TRIAL_WALL_TIMEOUT",
            "WORKER_ERROR",
            "HARNESS_ERROR",
            "PROVIDER_ERROR",
            "PROVIDER_ATTEMPT_TIMEOUT",
            "PROVIDER_STREAM_IDLE_TIMEOUT",
            "TOKEN_USAGE_UNAVAILABLE",
            "UNKNOWN",
        }:
            state["status"] = "STOPPED"
            state["stop_reason"] = "INFRASTRUCTURE_OR_USAGE_FAILURE"
        elif state["usage"]["total_tokens_including_cache"] >= MAX_TOKENS_TOTAL:
            state["status"] = "STOPPED"
            state["stop_reason"] = "TOTAL_TOKEN_CAP_REACHED"
        if state["status"] == "STOPPED":
            state["completed_at"] = datetime.now(UTC).isoformat()
        elif state["launched_trial_count"] == 4:
            state["status"] = "COMPLETE"
            state["stop_reason"] = "FOUR_TRIALS_VALIDATED"
            state["completed_at"] = datetime.now(UTC).isoformat()
    except Exception as exc:
        # 校验失败时仍读取已归档诊断小计，不能把有事件的 trial 写成零用量完整。
        trial_root = arm_dir / CASE_ID / "trial-1"
        diagnostic_path = trial_root / "execution_diagnostics.jsonl"
        if diagnostic_path.is_file():
            row["usage"] = _usage_from_diagnostics(diagnostic_path)
        result_path = trial_root / "result.json"
        if result_path.is_file():
            try:
                partial_result = _read_json(result_path)
                row["classification"] = partial_result.get("classification")
                row["execution_outcome"] = partial_result.get("execution_outcome")
                row["score_status"] = partial_result.get("score_status")
                row["raw_result_path"] = result_path.relative_to(ROOT).as_posix()
            except (OSError, json.JSONDecodeError):
                pass
        row.update(
            {
                "launch_state": "POST_LAUNCH_VALIDATION_FAILED",
                "finished_at": datetime.now(UTC).isoformat(),
                "error_type": type(exc).__name__,
                "error_summary": (
                    "Trial validation failed; raw evidence and known usage are retained."
                ),
            }
        )
        state["current_launch"] = None
        state["status"] = "STOPPED"
        state["stop_reason"] = "POST_TRIAL_VALIDATION_FAILED"
        state["completed_at"] = datetime.now(UTC).isoformat()
    _persist(state, identity)
    return state


# 命令行只准备计划、启动一个槽或查看状态；不自动跨臂重试。
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--prepare-only", action="store_true")
    modes.add_argument("--launch-next", action="store_true")
    modes.add_argument("--status", action="store_true")
    args = parser.parse_args()
    try:
        if args.prepare_only:
            state = _prepare()
        elif args.status:
            _loaded, _prompts, _appendix, identity, state = _load_prepared()
            _persist(state, identity)
        else:
            state = asyncio.run(_launch_next())
        print(
            json.dumps(
                {
                    "experiment_id": RUN_ID,
                    "status": state["status"],
                    "stop_reason": state.get("stop_reason"),
                    "launched_trial_count": state["launched_trial_count"],
                    "usage": state["usage"],
                    "output_root": OUTPUT_ROOT.relative_to(ROOT).as_posix(),
                    "report_path": REPORT_PATH.relative_to(ROOT).as_posix(),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if state["status"] in {"PREPARED", "READY", "COMPLETE"} else 2
    except Exception as exc:
        print(
            json.dumps({"status": "BLOCKED", "error_type": type(exc).__name__}, ensure_ascii=False)
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
