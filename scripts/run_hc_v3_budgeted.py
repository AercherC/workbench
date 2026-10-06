"""按 HC-v2 冻结 scorer 执行单次低额度 HC02 试测；支持纯离线 preflight。"""

# ruff: noqa: E402  # 直运行入口需先固定仓库导入根再加载仓库模块

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
# 支持从任意当前目录直接运行脚本时导入仓库内评测模块。
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evals.coding_capability_v1.grader import validate_case
from evals.coding_capability_v1.loader import case_hash
from scripts.run_hc_v2_budgeted import (
    BatchBudget,
    TrialUsage,
    _result_source,
    _update_report,
    _write_json,
    read_trial_usage,
    verify_frozen_identity,
)

PARENT_FREEZE_PATH = PROJECT_ROOT / "evals/coding_capability_v1/hc_v2_test_protocol_v2_freeze_manifest.json"
BATCH_PLAN_PATH = PROJECT_ROOT / "evals/coding_capability_v1/hc_v2_test_protocol_v3_freeze_manifest.json"
DEFAULT_OUTPUT = PROJECT_ROOT / "eval_output/phase7b-r6-hc-v2-protocol-v3-HC02-20260927"
FIXED_CASE_IDS = ("HC02",)
DEFAULT_MAX_TRIALS = 1
MAX_ALLOWED_TRIALS = 1
MAX_MODEL_RESPONSES_PER_TRIAL = 39
MAX_TOKENS_PER_TRIAL = 400_000
DEFAULT_MAX_TOKENS = 400_000
MAX_ALLOWED_TOKENS = 400_000
ORACLE_RUNS = 5


# 读取并校验独立批次计划，同时复核父冻结的 scorer、case 与运行环境身份。
def verify_batch_identity() -> dict[str, Any]:
    plan = json.loads(BATCH_PLAN_PATH.read_text(encoding="utf-8"))
    if (
        plan.get("manifest") != "HC-v2-test-batch-plan"
        or plan.get("protocol_version") != "HC-v2-test-protocol-v3"
        or plan.get("status") != "PREPARED_NOT_RUN"
    ):
        raise RuntimeError("HC-v3 batch plan is not the prepared frozen plan")

    parent = verify_frozen_identity(PARENT_FREEZE_PATH)
    parent_digest = hashlib.sha256(PARENT_FREEZE_PATH.read_bytes()).hexdigest()
    scoring = plan.get("scoring_protocol", {})
    expected_scoring = {
        "parent_freeze_path": PARENT_FREEZE_PATH.relative_to(PROJECT_ROOT).as_posix(),
        "parent_freeze_sha256": parent_digest,
        "parent_protocol_version": parent["freeze"].get("protocol_version"),
        "runtime_baseline_hash": parent["runtime_baseline_hash"],
        "evaluation_protocol_hash": parent["evaluation_protocol_hash"],
        "suite_hash": parent["suite_hash"],
    }
    if any(scoring.get(key) != value for key, value in expected_scoring.items()):
        raise RuntimeError("HC-v3 scoring identity differs from the v2 frozen scorer")

    selection = plan.get("batch_selection", {})
    if selection.get("case_ids") != list(FIXED_CASE_IDS):
        raise RuntimeError("HC-v3 batch cases are fixed to HC02 and HC08")
    current_cases = {loaded.case.case_id: loaded for loaded in parent["cases"]}
    frozen_cases = {item["case_id"]: item for item in parent["freeze"].get("cases", [])}
    selected_cases = selection.get("cases", [])
    expected_case_ids = set(FIXED_CASE_IDS)
    if {item.get("case_id") for item in selected_cases} != expected_case_ids:
        raise RuntimeError("HC-v3 batch selection metadata is incomplete")
    for item in selected_cases:
        case_id = item["case_id"]
        frozen = frozen_cases.get(case_id, {})
        loaded = current_cases.get(case_id)
        if loaded is None or any(
            (
                item.get("case_hash") != frozen.get("case_hash"),
                item.get("case_hash") != case_hash(loaded),
                item.get("primary_capability") != frozen.get("primary_capability"),
                item.get("wall_timeout_seconds") != frozen.get("wall_timeout_seconds"),
            )
        ):
            raise RuntimeError(f"HC-v3 selected case differs from the parent freeze: {case_id}")

    budget_policy = plan.get("budget_policy", {})
    expected_limits = {
        "max_trial_launches": MAX_ALLOWED_TRIALS,
        "max_model_responses_per_trial": MAX_MODEL_RESPONSES_PER_TRIAL,
        "max_tokens_per_trial_including_cache": MAX_TOKENS_PER_TRIAL,
        "max_batch_tokens_including_cache": MAX_ALLOWED_TOKENS,
        "oracle_runs_per_case": ORACLE_RUNS,
    }
    if any(budget_policy.get(key) != value for key, value in expected_limits.items()):
        raise RuntimeError("HC-v3 batch limits differ from the prepared plan")
    if budget_policy.get("case_wall_timeouts_seconds") != {
        case_id: frozen_cases[case_id]["wall_timeout_seconds"] for case_id in FIXED_CASE_IDS
    }:
        raise RuntimeError("HC-v3 case wall timeouts differ from the parent freeze")

    source_hashes = plan.get("source_code", {}).get("sha256_files", {})
    runner_hash = source_hashes.get("scripts/run_hc_v3_budgeted.py")
    current_runner_hash = hashlib.sha256(Path(__file__).resolve().read_bytes()).hexdigest()
    if runner_hash != current_runner_hash:
        raise RuntimeError("HC-v3 budget runner differs from the prepared plan")
    return {
        **parent,
        "plan": plan,
        "plan_hash": hashlib.sha256(BATCH_PLAN_PATH.read_bytes()).hexdigest(),
        "parent_freeze_hash": parent_digest,
        "runner_hash": current_runner_hash,
        "cases_by_id": current_cases,
    }


# 只在离线模式验证 HC02 的 baseline、oracle、hidden 与 workspace 隔离。
def run_preflight(identity: dict[str, Any]) -> list[dict[str, Any]]:
    results = [
        validate_case(identity["cases_by_id"][case_id], oracle_runs=ORACLE_RUNS).model_dump()
        for case_id in FIXED_CASE_IDS
    ]
    return results


# 执行唯一 HC02 trial，并将 400000 token（含缓存）上限实际传给单题 CLI。
def _run_hc02_cli_case(case_id: str, output_dir: Path, resume_from: Path | None) -> int:
    if case_id != "HC02" or resume_from is not None:
        raise RuntimeError("HC-v3 low-budget trial only permits a fresh HC02 launch")
    command = [
        sys.executable,
        "-m",
        "evals.coding_capability_v1.cli",
        "--suite",
        "hc-v2-test",
        "--case",
        case_id,
        "--output",
        str(output_dir),
        "--max-model-responses",
        str(MAX_MODEL_RESPONSES_PER_TRIAL),
        "--max-tokens-including-cache",
        str(MAX_TOKENS_PER_TRIAL),
    ]
    completed = subprocess.run(command, cwd=PROJECT_ROOT, check=False)
    return completed.returncode


# 将批次报告中的 token 分项严格还原为预算对象。
def _usage_from_dict(payload: dict[str, Any]) -> TrialUsage:
    names = {
        "input_tokens": "input_tokens",
        "output_tokens": "output_tokens",
        "cache_read_tokens": "cache_read_tokens",
        "cache_creation_tokens": "cache_creation_tokens",
        "provider_response_count": "llm_usage_events",
    }
    values: dict[str, int] = {}
    for field, target in names.items():
        value = payload.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise RuntimeError(f"resume token usage is invalid: {field}")
        values[target] = value
    complete = payload.get("token_usage_complete")
    if not isinstance(complete, bool):
        raise RuntimeError("resume token usage completeness is missing")
    return TrialUsage(**values, token_usage_complete=complete)


# 汇总已知完整用量；遇到中断中的 trial 时保留未知状态并禁止重放。
def _restore_previous_batch(
    resume_from: Path,
    identity: dict[str, Any],
    budget: BatchBudget,
) -> tuple[list[dict[str, Any]], str | None]:
    manifest_path = resume_from / "budgeted_batch_manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError("resume source is not an HC-v3 budget-controlled batch")
    source = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (
        source.get("protocol_version") != identity["plan"]["protocol_version"]
        or source.get("batch_plan_sha256") != identity["plan_hash"]
        or source.get("runtime_baseline_hash") != identity["runtime_baseline_hash"]
        or source.get("evaluation_protocol_hash") != identity["evaluation_protocol_hash"]
        or source.get("suite_hash") != identity["suite_hash"]
        or source.get("max_tokens_including_cache") != budget.max_tokens
    ):
        raise RuntimeError("resume source identity or token ceiling differs from HC-v3")

    rows = source.get("trials", [])
    if not isinstance(rows, list) or len(rows) > len(FIXED_CASE_IDS):
        raise RuntimeError("resume source trial list is invalid")
    row_ids = [row.get("case_id") for row in rows if isinstance(row, dict)]
    if len(row_ids) != len(rows) or len(set(row_ids)) != len(row_ids) or any(
        case_id not in FIXED_CASE_IDS for case_id in row_ids
    ):
        raise RuntimeError("resume source contains duplicate or unplanned cases")
    launched_count = sum(row.get("trial_launched") is True for row in rows)
    if source.get("launched_trial_count") != launched_count or launched_count > MAX_ALLOWED_TRIALS:
        raise RuntimeError("resume source launch count does not match its trial records")
    budget.launched_trials = launched_count

    restored: list[dict[str, Any]] = []
    unsafe_reason: str | None = None
    for row in rows:
        restored_row = {**row, "origin": "reused", "launched_in_this_run": False}
        if row.get("trial_launched") is not True:
            unsafe_reason = "PRIOR_TRIAL_LAUNCH_UNCONFIRMED_NOT_RETRIED"
            restored.append(restored_row)
            break
        if row.get("launch_state") != "FINISHED" or row.get("score_status") != "SCORED":
            unsafe_reason = (
                "PRIOR_LAUNCH_INCOMPLETE_NOT_RETRIED"
                if row.get("launch_state") == "LAUNCHING"
                else "PRIOR_UNSCORED_TRIAL_NOT_RETRIED"
            )
            restored.append(restored_row)
            break
        result_path_raw = row.get("result_path")
        if not isinstance(result_path_raw, str) or not Path(result_path_raw).is_file():
            unsafe_reason = "PRIOR_TRIAL_RESULT_MISSING_NOT_RETRIED"
            restored.append(restored_row)
            break
        result_path = Path(result_path_raw).resolve()
        try:
            result_path.relative_to(resume_from.resolve())
        except ValueError as error:
            raise RuntimeError("resume trial result is outside its source batch") from error
        result = json.loads(result_path.read_text(encoding="utf-8"))
        if result.get("case_id") != row["case_id"] or result.get("score_status") != "SCORED":
            unsafe_reason = "PRIOR_TRIAL_RESULT_IDENTITY_MISMATCH"
            restored.append(restored_row)
            break
        usage = read_trial_usage(result_path)
        if not usage.token_usage_complete or usage.total_tokens == 0:
            unsafe_reason = "PRIOR_TOKEN_USAGE_UNAVAILABLE_NOT_RETRIED"
            restored.append(restored_row)
            break
        budget.record_trial(usage, "SCORED")
        restored_row["result_path"] = str(result_path.resolve())
        restored_row["usage"] = usage.as_dict()
        restored_row["score_status"] = "SCORED"
        restored.append(restored_row)

    if unsafe_reason is not None:
        budget.usage = replace(budget.usage, token_usage_complete=False)
        return restored, unsafe_reason

    reported_usage = _usage_from_dict(source.get("usage", {}))
    if reported_usage.as_dict() != budget.usage.as_dict():
        raise RuntimeError("resume source usage summary differs from its scored trial artifacts")
    return restored, budget.stop_reason


# 运行唯一 HC02 trial；外部 CLI 调用前先落盘启动槽，避免恢复时重复启动。
def run_budgeted_batch(
    *,
    output_dir: Path,
    max_trials: int = DEFAULT_MAX_TRIALS,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    resume_from: Path | None = None,
    command_runner: Any = _run_hc02_cli_case,
) -> dict[str, Any]:
    if not 1 <= max_trials <= MAX_ALLOWED_TRIALS:
        raise ValueError(f"max_trials must be between 1 and {MAX_ALLOWED_TRIALS}")
    if not 1 <= max_tokens <= MAX_ALLOWED_TOKENS:
        raise ValueError(f"max_tokens must be between 1 and {MAX_ALLOWED_TOKENS}")
    identity = verify_batch_identity()
    if output_dir.exists() and any(output_dir.iterdir()):
        raise RuntimeError(f"output directory is not empty: {output_dir}")
    if resume_from is not None and output_dir.resolve() == resume_from.resolve():
        raise RuntimeError("resume output must be a new directory")

    output_dir.mkdir(parents=True, exist_ok=True)
    budget = BatchBudget(max_trials=max_trials, max_tokens=max_tokens)
    planned: list[dict[str, Any]] = []
    resume_stop: str | None = None
    if resume_from is not None:
        planned, resume_stop = _restore_previous_batch(resume_from, identity, budget)
        if resume_stop is not None:
            budget.stop_reason = resume_stop

    report: dict[str, Any] = {
        "schema_version": 1,
        "evaluation_mode": "REAL_MODEL_FROZEN_CAPABILITY",
        "capability_score_eligible": True,
        "run_id": output_dir.name,
        "started_at": datetime.now(UTC).isoformat(),
        "protocol_version": identity["plan"]["protocol_version"],
        "batch_plan_sha256": identity["plan_hash"],
        "parent_freeze_sha256": identity["parent_freeze_hash"],
        "scoring_protocol": identity["plan"]["scoring_protocol"],
        "batch_selection": identity["plan"]["batch_selection"],
        "model": identity["freeze"]["model"],
        "tool_whitelist": identity["freeze"]["tool_whitelist"],
        "budgeted_runner_sha256": identity["runner_hash"],
        "max_trial_launches": max_trials,
        "launched_in_this_run_count": 0,
        "max_tokens_including_cache": max_tokens,
        "single_trial_model_budget": {
            "max_model_responses": MAX_MODEL_RESPONSES_PER_TRIAL,
            "max_tokens_including_cache": MAX_TOKENS_PER_TRIAL,
            "check_boundary": "after each completed response, before the next model request",
            "in_flight_response_may_exceed_token_limit": True,
        },
        "token_cap_note": (
            "The 400000-token single-trial and batch caps are checked after a response completes; "
            "an in-flight response may cross either cap, and its observed usage is saved before stopping."
        ),
        "runtime_baseline_hash": identity["runtime_baseline_hash"],
        "evaluation_protocol_hash": identity["evaluation_protocol_hash"],
        "suite_hash": identity["suite_hash"],
        "trials": planned,
        "launched_trial_count": budget.launched_trials,
        "scored_trial_count": 0,
        "not_scored_trial_count": 0,
        "usage": budget.usage.as_dict(),
        "inflight_case_id": None,
        "stop_reason": resume_stop,
        "status": "RUNNING",
    }
    report_path = output_dir / "budgeted_batch_manifest.json"

    def save_report() -> None:
        # 每个 trial 边界落盘计数与 usage，供续跑前验证身份和恢复停止状态。
        report["launched_trial_count"] = budget.launched_trials
        report["scored_trial_count"] = sum(row.get("score_status") == "SCORED" for row in planned)
        report["not_scored_trial_count"] = sum(
            row.get("score_status") != "SCORED" for row in planned
        )
        report["trials"] = planned
        _update_report(report, budget)
        _write_json(report_path, report)

    save_report()
    if resume_stop is not None:
        report["stop_reason"] = resume_stop
        report["status"] = "STOPPED"
        report["completed_at"] = datetime.now(UTC).isoformat()
        save_report()
        return report

    completed_ids = {row["case_id"] for row in planned}
    for case_id in FIXED_CASE_IDS:
        if case_id in completed_ids:
            continue
        if not budget.can_start_trial():
            break

        # 先记账并持久化启动槽；进程中断时恢复入口不会重放这个 trial。
        budget.mark_trial_started()
        trial_row: dict[str, Any] = {
            "case_id": case_id,
            "origin": "new",
            "trial_launched": True,
            "launched_in_this_run": True,
            "launch_state": "LAUNCHING",
            "score_status": "NOT_SCORED",
            "usage": TrialUsage(token_usage_complete=False).as_dict(),
            "result_path": None,
        }
        planned.append(trial_row)
        report["launched_in_this_run_count"] += 1
        report["inflight_case_id"] = case_id
        save_report()

        case_output = output_dir / case_id
        returncode = command_runner(case_id, case_output, None)
        result_path, origin = _result_source(case_output, case_id)
        if result_path is None or not result_path.is_file():
            trial_row.update(
                {
                    "origin": origin or "unknown",
                    "cli_returncode": returncode,
                    "launch_state": "NO_RESULT",
                    "usage": TrialUsage(token_usage_complete=False).as_dict(),
                }
            )
            budget.usage = replace(budget.usage, token_usage_complete=False)
            budget.stop_reason = (
                "TRIAL_RESULT_MISSING" if case_output.exists() else "PREFLIGHT_OR_LAUNCH_FAILED"
            )
            report["inflight_case_id"] = None
            report["stop_reason"] = budget.stop_reason
            report["status"] = "STOPPED"
            save_report()
            break

        result = json.loads(result_path.read_text(encoding="utf-8"))
        score_status = str(result.get("score_status", "NOT_SCORED"))
        usage = read_trial_usage(result_path)
        budget.record_trial(usage, score_status)
        trial_row.update(
            {
                "origin": origin or "unknown",
                "launch_state": "FINISHED",
                "cli_returncode": returncode,
                "classification": result.get("classification"),
                "score_status": score_status,
                "execution_outcome": result.get("execution_outcome"),
                "result_path": str(result_path.resolve()),
                "usage": usage.as_dict(),
            }
        )
        report["inflight_case_id"] = None
        if score_status != "SCORED":
            report["stop_detail"] = {
                "case_id": case_id,
                "execution_outcome": result.get("execution_outcome"),
                "score_reason": result.get("score_reason"),
                "token_usage_complete": usage.token_usage_complete,
            }
        if not usage.token_usage_complete and budget.stop_reason is None:
            budget.stop_reason = "TOKEN_USAGE_UNAVAILABLE"
        if usage.total_tokens == 0 and budget.stop_reason is None:
            budget.stop_reason = "TOKEN_USAGE_UNAVAILABLE"
        if budget.stop_reason is None and returncode != 0:
            budget.stop_reason = f"CLI_EXIT_{returncode}"
        if budget.stop_reason is not None:
            report["stop_reason"] = budget.stop_reason
            report["status"] = "STOPPED"
        save_report()
        if budget.stop_reason is not None:
            break

    if report["status"] != "STOPPED":
        if len(planned) == len(FIXED_CASE_IDS) and all(
            row.get("score_status") == "SCORED" for row in planned
        ):
            final_stop_reason = "ALL_CASES_COMPLETED"
            report["status"] = "COMPLETE"
        else:
            final_stop_reason = budget.stop_reason or "BATCH_CAP_REACHED"
            report["status"] = "STOPPED"
        report["stop_reason"] = final_stop_reason
        budget.stop_reason = final_stop_reason
    report["completed_at"] = datetime.now(UTC).isoformat()
    save_report()
    return report


# 提供身份复核、离线 preflight 或正式批次三种明确入口。
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--resume-from",
        type=Path,
        help="从同一 v3 批次只读复用已评分 trial；未评分或中断 trial 绝不重试",
    )
    parser.add_argument(
        "--preflight-only",
        action="store_true",
        help="只重算冻结身份并离线验证 HC02 baseline、oracle、hidden 与隔离，不运行 Agent",
    )
    args = parser.parse_args(argv)
    if args.preflight_only:
        identity = verify_batch_identity()
        results = run_preflight(identity)
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0 if all(result["valid"] for result in results) else 2
    if os.environ.get("KAMA_TEST_LLM"):
        raise SystemExit("refusing formal evaluation while KAMA_TEST_LLM is set")
    report = run_budgeted_batch(
        output_dir=args.output.resolve(),
        max_trials=DEFAULT_MAX_TRIALS,
        max_tokens=DEFAULT_MAX_TOKENS,
        resume_from=args.resume_from.resolve() if args.resume_from else None,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
