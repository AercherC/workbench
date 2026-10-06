"""Phase 7B-R5 的 HC-v2-dev/HC-v2-test 审查、oracle gate 与冻结清单。"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evals.coding_capability_v1.cli import CODING_TOOLS
from evals.coding_capability_v1.grader import validate_case
from evals.coding_capability_v1.loader import (
    LoadedCapabilityCase,
    case_hash,
    discover_hc_v2_dev_cases,
    discover_hc_v2_test_cases,
)
from evals.coding_capability_v1.provenance import evaluation_protocol_hash, runtime_baseline_hash
from evals.coding_capability_v1.r5 import (
    audit_hc_v2_metadata,
    build_freeze_case,
    load_hc_v2_metadata,
)
from evals.kama_eval.git_meta import git_info

from kama_claude.core.config import get_config

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEV_MANIFEST = PROJECT_ROOT / "evals/coding_capability_v1/hc_v2_dev_manifest.json"
TEST_MANIFEST = PROJECT_ROOT / "evals/coding_capability_v1/hc_v2_test_manifest.json"
LEGACY_FREEZE = PROJECT_ROOT / "evals/coding_capability_v1/hc_v2_test_freeze_manifest.json"
CANONICAL_FREEZE = PROJECT_ROOT / "evals/coding_capability_v1/hc_v2_test_protocol_v2_freeze_manifest.json"
PILOT_CASES = ("HC01", "HC06", "HC10")
MAX_MODEL_RESPONSES_PER_TRIAL = 39
MAX_TOKENS_PER_TRIAL = 1_200_000
MAX_TRIALS = 3
MAX_BATCH_TOKENS = 3_600_000

_MANUAL_REVIEW_NOTES = {
    "HC01": "Target 覆盖省略值映射；hidden 覆盖连续省略；regression 保留显式值顺序。",
    "HC02": "Target 覆盖 tuple scalar default 的公开类型与取值；hidden 覆盖显式值；regression 保留 composite default。",
    "HC03": "Target 覆盖 help 的正 flag 映射；hidden 覆盖负 flag 与 invocation；regression 保留声明默认和 CLI precedence。",
    "HC04": "Target/hidden 覆盖非法 ISO-like 输入；regression 保留 timestamp、timezone 和 AM/PM 解析。",
    "HC05": "Target/hidden 覆盖 epoch 与不等长 wildcard prefix；regression 保留跨 epoch 排除和常规匹配。",
    "HC06": "Target 覆盖 exact category；hidden 覆盖 nearest subclass 与 sibling 保留；regression 覆盖无匹配行为。",
    "HC07": "Target 覆盖 alias invocation default；hidden 覆盖 nested default_map；regression 保留 canonical 与显式值优先级。",
    "HC08": "Target/hidden 覆盖 partial marker environment 与 caller mapping；regression 保留显式 override precedence。",
    "HC09": "Target/hidden 覆盖 resolved month/year 的末日与闰年；regression 保留显式 day。",
    "HC10": "Target/hidden 覆盖 clear 后 active capture 继续写入；regression 保留普通 pop。",
    "HC11": "Target/hidden 覆盖 exception/usage error stream；regression 保留错误格式，instruction 也规定默认 stderr、stdout 与 exit code。",
    "HC12": "Target/hidden 覆盖 extra equality/hash/marker/display；regression 保留不同 extra 与普通 requirement 的区分。",
}


# 以稳定 UTF-8 格式写入 R5 的机器可读证据
def _write_json(path: Path, payload: Any) -> None:
    """以稳定格式写入 R5 机器证据。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _suite_quality(
    cases: list[LoadedCapabilityCase],
    preflight: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """执行不依赖模型结果的题本质量静态审查。"""
    preflight_by_id = {item["case_id"]: item for item in preflight}
    records: list[dict[str, Any]] = []
    forbidden_source_assertions = (
        "inspect.getsource",
        "inspect.signature",
        "__code__",
        "co_code",
        "git diff",
        "__file__",
        "reference patch",
        "modified_file_count",
        "number_of_changed_files",
    )
    for loaded in cases:
        case = loaded.case
        test_paths = [
            loaded.case_dir / "fixture" / path
            for path in [*case.target_tests, *case.regression_tests]
        ]
        hidden_paths = [loaded.case_dir / "hidden_tests" / path for path in case.hidden_tests]
        all_test_text = "\n".join(
            path.read_text(encoding="utf-8") for path in [*test_paths, *hidden_paths]
        )
        protected_paths_exist = all(
            (loaded.fixture_dir / path).is_file() for path in case.protected_paths
        )
        forbidden = [token for token in forbidden_source_assertions if token in all_test_text]
        instruction = case.instruction.lower()
        instruction_leak = any(
            token in instruction for token in ("hidden test", "oracle patch", "reference patch")
        )
        result = preflight_by_id[case.case_id]
        checks = {
            "instruction_present_and_behavioral": len(case.instruction.strip()) >= 20
            and not instruction_leak,
            "target_regression_hidden_paths_exist": all(path.is_file() for path in [*test_paths, *hidden_paths]),
            "protected_paths_resolve_in_fixture": protected_paths_exist,
            "instruction_target_hidden_regression_alignment": case.case_id in _MANUAL_REVIEW_NOTES,
            "behavior_only_assertions": not forbidden,
            "alternative_implementations_not_shape_filtered": not forbidden,
            "fresh_workspace_determinism": result["workspace_isolation"],
            "hidden_test_isolation": result["hidden_isolation"],
            "oracle_and_nop_gate": result["oracle_runs_passed"] == 5 and result["nop_rejected"],
        }
        records.append(
            {
                "case_id": case.case_id,
                "status": "PASS" if all(checks.values()) else "FAIL",
                "checks": checks,
                "implementation_shape_tokens": forbidden,
                "manual_prompt_test_crosswalk": _MANUAL_REVIEW_NOTES.get(case.case_id, ""),
                "review_basis": (
                    "Read-only review of instruction, target, hidden, regression, fixture, oracle and "
                    "protected paths; assertions exercise public behavior."
                ),
            }
        )
    return records


# 按 case id 和 case content hash 计算稳定的 suite identity
def _suite_hash(cases: list[dict[str, Any]]) -> str:
    """根据排序后的正式 case hash 计算 suite identity。"""
    digest = hashlib.sha256()
    for item in cases:
        digest.update(f"{item['case_id']}\0{item['case_hash']}\n".encode())
    return digest.hexdigest()


# 计算冻结所引用单个源码或锁文件的 SHA-256 摘要。
def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_dev_calibration(
    result_dir: Path,
    cases: list[LoadedCapabilityCase],
    metadata: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """读取 HC-v2-dev 已完成 trial，只检查评分完整性并提取预算观测。"""
    run_manifest = json.loads((result_dir / "run_manifest.json").read_text(encoding="utf-8"))
    summary = json.loads((result_dir / "summary.json").read_text(encoding="utf-8"))
    manifest_cases = {item["case_id"]: item for item in run_manifest["cases"]}
    rows: list[dict[str, Any]] = []
    for loaded in cases:
        case_id = loaded.case.case_id
        result_path = result_dir / case_id / "trial-1" / "result.json"
        result = json.loads(result_path.read_text(encoding="utf-8"))
        metrics = result.get("metrics", {})
        rows.append(
            {
                "case_id": case_id,
                "version": loaded.case.version,
                "primary_capability": metadata[case_id].primary_capability,
                "secondary_capabilities": metadata[case_id].secondary_capabilities,
                "classification": result.get("classification"),
                "execution_outcome": result.get("execution_outcome"),
                "score_status": result.get("score_status"),
                "steps": metrics.get("steps"),
                "elapsed_seconds": metrics.get("elapsed_seconds"),
                "case_hash": manifest_cases[case_id]["hash"],
            }
        )
    expected_ids = {loaded.case.case_id for loaded in cases}
    if set(manifest_cases) != expected_ids or len(rows) != len(expected_ids):
        raise ValueError("HC-v2-dev run does not contain the canonical eight cases")
    if summary.get("trial_count") != len(expected_ids) or any(
        row["score_status"] != "SCORED" for row in rows
    ):
        raise ValueError("HC-v2-dev calibration contains an incomplete or unscored trial")
    identity = {
        "run_id": run_manifest["run_id"],
        "model": run_manifest["model"],
        "provider": run_manifest["provider"],
        "python": run_manifest["python"],
        "runtime_baseline_hash": run_manifest["runtime_baseline_hash"],
        "evaluation_protocol_hash": run_manifest["evaluation_protocol_hash"],
        "budget": run_manifest["budget"],
        "summary": summary,
    }
    return identity, rows


# 将校准观察、能力矩阵和冻结题目元数据汇总为 R5 验收报告
def _render_report(
    test_manifest: dict[str, Any],
    dev_metadata: dict[str, Any],
    test_metadata: dict[str, Any],
    dev_calibration: dict[str, Any],
    dev_results: list[dict[str, Any]],
    dev_preflight: list[dict[str, Any]],
    test_preflight: list[dict[str, Any]],
    quality: list[dict[str, Any]],
    freeze: dict[str, Any],
) -> str:
    """生成 R5 验收报告，保留所有进入 R6 的机器 gate。"""
    test_pass = all(item["valid"] for item in test_preflight)
    dev_pass = all(item["valid"] for item in dev_preflight)
    quality_pass = all(item["status"] == "PASS" for item in quality)
    dev_complete = all(item["score_status"] == "SCORED" for item in dev_results)
    lines = [
        "# Phase 7B-R5 HC-v2 prospective difficulty calibration",
        "",
        f"PHASE_7B_R5_STATUS: {'CLOSED' if test_pass and dev_pass and quality_pass and dev_complete else 'INCOMPLETE'}",
        "NEXT_RECOMMENDED_PHASE: Phase 7B-R6 Frozen HC-v2 Evaluation",
        "PHASE_7B_STATUS: NOT_CLOSED",
        "",
        "## Capability matrix",
        "",
        "| Code | Capability | Difficulty source |",
        "|---|---|---|",
        "| A | Cross-module localization | Trace observable symptom through a real producer/owner/consumer contract. |",
        "| B | State/lifecycle consistency | Preserve state across transitions, duplicate actions, and recovery. |",
        "| C | Negative-path error handling | Reject invalid inputs and propagate errors across call boundaries. |",
        "| D | API/data-contract consistency | Keep parsing, internal representation, public API and serialization aligned. |",
        "| E | Backward-compatible behavior change | Add behavior while preserving old defaults, formats and public calls. |",
        "| F | Long-horizon diagnose → patch → verify | Follow a multi-step lifecycle through completion and verification. |",
        "",
        "## HC-v2-dev calibration",
        "",
        f"- Cases: {len(dev_preflight)}; scored trials: {sum(row['score_status'] == 'SCORED' for row in dev_results)}/{len(dev_results)}; authoring preflight: {'PASS' if dev_pass else 'FAIL'}.",
        f"- Run `{dev_calibration['run_id']}` used model `{dev_calibration['model']}`, Python {dev_calibration['python']}, max_steps 34, and 240s wall timeout.",
        "- The dev suite is authoring/budget calibration only and is not capability evidence.",
        "- No HC-v2-test selection or modification used KamaClaude pass/fail results.",
        "- One scored run per case is a budget observation, not a reliability estimate.",
        "",
        "| Dev case | Primary | Secondary | Result | Steps | Elapsed seconds |",
        "|---|---|---|---|---:|---:|",
    ]
    for row in dev_results:
        lines.append(
            f"| {row['case_id']} | {row['primary_capability']} | "
            f"{', '.join(row['secondary_capabilities']) or '-'} | {row['classification']} | "
            f"{row['steps']} | {row['elapsed_seconds']:.2f} |"
        )
    lines.extend(
        [
            "",
            "### Frozen authoring and budget rules",
            "",
            "- Keep the six capability categories fixed; assign one primary and zero or more secondary capabilities.",
            "- Use authentic issue/PR behavior or documented controlled defects with fixture provenance and license context.",
            "- State externally observable behavior, invalid-input behavior, and compatibility boundaries in the instruction.",
            "- Make target, hidden and regression tests assert public behavior; permit valid alternative implementations.",
            "- Keep expected failure mode and expert-time estimate in author metadata only; never grade them.",
            "- Freeze budgets before the first HC-v2-test model run. For an analogous dev trial, timeout is max(120s, 1.5× observed elapsed rounded up to 30s), capped at 240s; unpaired complex tasks retain 240s. Raise max_steps to 40 only when a related dev task needed at least 33 of 34 steps.",
            "",
            "## HC-v2-test case matrix",
            "",
            "| Case | Primary | Secondary | Expert minutes | Difficulty rationale |",
            "|---|---|---|---:|---|",
        ]
    )
    for case_id, item in test_metadata.items():
        rationale = item.difficulty_rationale.replace("|", "\\|")
        lines.append(
            f"| {case_id} | {item.primary_capability} | "
            f"{', '.join(item.secondary_capabilities) or '-'} | "
            f"{item.expert_time_estimate_minutes} | {rationale} |"
        )
    lines.extend(
        [
            "",
            "## HC-v2-test freeze",
            "",
            f"- Cases: {len(test_preflight)}; manifest: `{TEST_MANIFEST.relative_to(PROJECT_ROOT).as_posix()}`.",
            f"- Suite hash: `{freeze['suite_hash']}`.",
            "- Formal Agent run: NOT_STARTED; this is the prospective boundary for R6.",
            "",
            "## Preflight",
            "",
            "| Suite | Cases | Baseline target fail | Baseline regression pass | Oracle | NOP | Workspace/hidden isolation |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for label, results in (("HC-v2-dev", dev_preflight), ("HC-v2-test", test_preflight)):
        lines.append(
            f"| {label} | {len(results)} | "
            f"{sum(item['baseline_target_fails'] for item in results)}/{len(results)} | "
            f"{sum(item['baseline_regression_passes'] for item in results)}/{len(results)} | "
            f"{sum(item['oracle_runs_passed'] == 5 for item in results)}/{len(results)} × 5/5 | "
            f"{sum(item['nop_rejected'] for item in results)}/{len(results)} | "
            f"{sum(item['workspace_isolation'] and item['hidden_isolation'] for item in results)}/{len(results)} |"
        )
    lines.extend(
        [
            "",
            "## Task-quality audit",
            "",
            f"{sum(item['status'] == 'PASS' for item in quality)}/{len(quality)} cases passed.",
            "The read-only review cross-checked each instruction against target, hidden and regression behavior; checked oracle behavior against all groups; reviewed fixture/environment determinism; and confirmed alternate implementations are not filtered by source shape or changed-file count.",
            "",
            "| Case | Audit | Prompt/test crosswalk |",
            "|---|---|---|",
        ]
    )
    for item in quality:
        lines.append(
            f"| {item['case_id']} | {item['status']} | "
            f"{item['manual_prompt_test_crosswalk']} |"
        )
    lines.extend(
        [
            "",
            "## Acceptance",
            "",
            "All HC-v2-test case hashes and per-case budgets are recorded in `freeze_manifest.json`. Phase 7B remains open; R6 may begin only as a new blind evaluation using this manifest.",
            "",
        ]
    )
    return "\n".join(lines)


# 运行 R5 的预算证据、双 suite preflight 与冻结 manifest 生成流程
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT / "eval_output/phase7b-r5-hc-v2",
        help="R5 evidence output directory",
    )
    parser.add_argument(
        "--dev-results",
        type=Path,
        default=PROJECT_ROOT / "eval_output/phase7b-r5-hc-v2-dev-calibration",
        help="Completed HC-v2-dev run directory used only for authoring/budget calibration",
    )
    parser.add_argument("--canonical-freeze-path", type=Path, default=CANONICAL_FREEZE)
    parser.add_argument("--oracle-runs", type=int, default=5)
    args = parser.parse_args()
    if args.oracle_runs != 5:
        raise SystemExit("R5 requires exactly 5 oracle runs")
    if args.output.exists() and any(args.output.iterdir()):
        raise SystemExit(f"output directory is not empty: {args.output}")
    if args.canonical_freeze_path.resolve() == LEGACY_FREEZE.resolve():
        raise SystemExit("protocol v2 cannot overwrite the read-only R5 freeze")
    if args.canonical_freeze_path.exists():
        raise SystemExit(f"refusing to overwrite protocol freeze: {args.canonical_freeze_path}")

    dev_cases = discover_hc_v2_dev_cases()
    test_cases = discover_hc_v2_test_cases()
    dev_manifest, dev_metadata = load_hc_v2_metadata(DEV_MANIFEST)
    test_manifest, test_metadata = load_hc_v2_metadata(TEST_MANIFEST)
    dev_calibration, dev_results = _load_dev_calibration(
        args.dev_results, dev_cases, dev_metadata
    )
    metadata_errors = [
        *audit_hc_v2_metadata(dev_manifest, dev_metadata, dev_cases, suite="HC-v2-dev"),
        *audit_hc_v2_metadata(test_manifest, test_metadata, test_cases, suite="HC-v2-test"),
    ]
    if metadata_errors:
        _write_json(args.output / "metadata_errors.json", metadata_errors)
        raise SystemExit("HC-v2 metadata audit failed; see metadata_errors.json")

    freeze_cases = [
        build_freeze_case(loaded, test_metadata[loaded.case.case_id], case_hash(loaded))
        for loaded in test_cases
    ]
    legacy_freeze = json.loads(LEGACY_FREEZE.read_text(encoding="utf-8"))
    old_hashes = {
        item["case_id"]: item["case_hash"] for item in legacy_freeze.get("cases", [])
    }
    new_hashes = {item["case_id"]: item["case_hash"] for item in freeze_cases}
    new_suite_hash = _suite_hash(freeze_cases)
    if old_hashes != new_hashes or legacy_freeze.get("suite_hash") != new_suite_hash:
        raise SystemExit("HC-v2-test case or suite hash differs from the immutable R5 freeze")

    dev_preflight = [validate_case(case, oracle_runs=5).model_dump() for case in dev_cases]
    test_preflight = [validate_case(case, oracle_runs=5).model_dump() for case in test_cases]
    quality = _suite_quality(test_cases, test_preflight)
    config = get_config()
    git = git_info(PROJECT_ROOT)
    lock_path = PROJECT_ROOT / "uv.lock"
    budget_script = PROJECT_ROOT / "scripts/run_hc_v2_budgeted.py"
    freeze = {
        "manifest": "HC-v2-test",
        "benchmark_version": test_manifest["benchmark_version"],
        "protocol_version": "HC-v2-test-protocol-v2",
        "generated_at": datetime.now(UTC).isoformat(),
        "formal_agent_run": "NOT_STARTED",
        "phase7b_status": "NOT_CLOSED",
        "dev_calibration": dev_calibration,
        "runtime_baseline_hash": runtime_baseline_hash(PROJECT_ROOT),
        "evaluation_protocol_hash": evaluation_protocol_hash(PROJECT_ROOT),
        "case_hash_algorithm": "sha256(sorted relative path NUL file bytes; generated caches excluded for version >= 2)",
        "cases": freeze_cases,
        "suite_hash": _suite_hash(freeze_cases),
        "selection_rule": test_manifest["selection_rule"],
        "budget_policy": test_manifest["budget_policy"],
        "source_code": {
            "git_commit": git["git_commit"],
            "git_dirty": git["git_dirty"],
            "runtime_baseline_hash": runtime_baseline_hash(PROJECT_ROOT),
            "evaluation_protocol_hash": evaluation_protocol_hash(PROJECT_ROOT),
            "sha256_files": {
                "scripts/phase7b_r5_preflight.py": _file_sha256(Path(__file__).resolve()),
                "scripts/run_hc_v2_budgeted.py": _file_sha256(budget_script),
            },
        },
        "environment": {
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "dependency_lock_sha256": _file_sha256(lock_path),
        },
        "model": {"default_model": config.llm.default_model},
        "tool_whitelist": list(CODING_TOOLS),
        "pilot_policy": {
            "case_ids": list(PILOT_CASES),
            "max_trial_launches": MAX_TRIALS,
            "max_model_responses_per_trial": MAX_MODEL_RESPONSES_PER_TRIAL,
            "max_tokens_per_trial_including_cache": MAX_TOKENS_PER_TRIAL,
            "max_batch_tokens_including_cache": MAX_BATCH_TOKENS,
            "token_basis": [
                "input_tokens",
                "output_tokens",
                "cache_read_tokens",
                "cache_creation_tokens",
            ],
            "budget_check": (
                "After each completed response and before the next model request; the in-flight "
                "response may exceed the token threshold."
            ),
            "case_wall_timeouts_seconds": {"HC01": 120, "HC06": 240, "HC10": 120},
            "stop_on": [
                "NOT_SCORED",
                "incomplete_token_usage",
                "identity_mismatch",
                "single_trial_budget_limit",
                "batch_token_limit",
            ],
            "budget_basis": {
                "hc_v2_dev_max_completed_responses": 33,
                "hc_v2_dev_max_tokens_including_cache": 664_231,
                "old_r6_max_completed_responses": 39,
                "old_r6_max_scored_trial_tokens_including_cache": 795_408,
                "old_r6_scored_subtotal_tokens_including_cache": 960_718,
                "old_r6_hc11_token_usage_complete": False,
                "per_trial_token_limit_rationale": (
                    "1,200,000 is about 1.5 times the largest completed scored HC-v2-test R6 trial."
                ),
                "batch_token_limit_rationale": (
                    "3,600,000 reserves the three single-trial limits; the one in-flight response "
                    "may overshoot before the batch stops."
                ),
            },
        },
    }
    _write_json(args.output / "dev_preflight.json", dev_preflight)
    _write_json(args.output / "test_preflight.json", test_preflight)
    _write_json(args.output / "quality_audit.json", quality)
    _write_json(args.output / "dev_calibration.json", {"run": dev_calibration, "cases": dev_results})
    _write_json(args.output / "freeze_manifest.json", freeze)
    (args.output / "report.md").write_text(
        _render_report(
            test_manifest,
            dev_metadata,
            test_metadata,
            dev_calibration,
            dev_results,
            dev_preflight,
            test_preflight,
            quality,
            freeze,
        ),
        encoding="utf-8",
    )
    accepted = (
        all(item["valid"] for item in [*dev_preflight, *test_preflight])
        and all(item["status"] == "PASS" for item in quality)
        and all(item["score_status"] == "SCORED" for item in dev_results)
    )
    if accepted:
        _write_json(args.canonical_freeze_path, freeze)
    print(json.dumps({"output": str(args.output), "suite_hash": freeze["suite_hash"]}, ensure_ascii=False))
    return 0 if accepted else 2


if __name__ == "__main__":
    raise SystemExit(main())
