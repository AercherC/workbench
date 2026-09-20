"""运行 Window A 的题本健康检查并输出 Real-Task Acceptance v2 报告。"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

try:  # 兼容直接脚本调用与 Harness package import。
    from ..schema import BENCHMARK_CLASS, EXECUTION_MODE, FILESYSTEM_ISOLATED, SCHEMA_VERSION
    from .common import RESULTS_ROOT, SUITE_ROOT, load_case, load_manifest, utc_now, write_json
    from .validate_case import validate_manifest
except ImportError:  # pragma: no cover - 仅直接脚本入口使用
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from common import RESULTS_ROOT, SUITE_ROOT, load_case, load_manifest, utc_now, write_json
    from schema import BENCHMARK_CLASS, EXECUTION_MODE, FILESYSTEM_ISOLATED, SCHEMA_VERSION
    from validate_case import validate_manifest


def invoke_prepare(case_id: str, run_id: str, mode: str) -> dict[str, Any]:
    """运行 prepare 子进程并解析其单行 JSON 输出。"""

    script = SUITE_ROOT / "runner" / "prepare_case.py"
    completed = subprocess.run(
        [sys.executable, str(script), case_id, "--run-id", run_id, "--mode", mode],
        cwd=SUITE_ROOT.parent.parent,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr.strip() or completed.stdout.strip())
    return json.loads(completed.stdout)


def invoke_verify(case_id: str, prepared: dict[str, Any]) -> dict[str, Any]:
    """运行 verifier 并读取 result.json；NOP 的预期失败不会丢失结果。"""

    script = SUITE_ROOT / "runner" / "verify_case.py"
    config_path = Path(str(prepared["config_path"]))
    completed = subprocess.run(
        [
            sys.executable,
            str(script),
            case_id,
            "--config",
            str(config_path),
            "--agent-finished",
        ],
        cwd=SUITE_ROOT.parent.parent,
        capture_output=True,
        text=True,
        check=False,
    )
    result_path = config_path.parent / "result.json"
    if not result_path.is_file():
        raise RuntimeError(completed.stderr.strip() or "verifier did not write result.json")
    result = json.loads(result_path.read_text(encoding="utf-8"))
    result["verifier_returncode"] = completed.returncode
    return result


def cleanup_prepared(prepared: dict[str, Any]) -> None:
    """只清理本次 prepare 创建且带有固定前缀的临时目录。"""

    workspace = Path(str(prepared["workspace"]))
    temp_root = workspace.parent
    if temp_root.name.startswith("kama_rta_") and temp_root.is_dir():
        shutil.rmtree(temp_root)


def validate_fresh_copy(case_id: str, run_id: str) -> dict[str, Any]:
    """验证 repo-root fresh copy 的 hash 可复现且不泄露 verifier 资产。"""

    first = invoke_prepare(case_id, f"{run_id}-fresh-a-{case_id}", "agent")
    second = invoke_prepare(case_id, f"{run_id}-fresh-b-{case_id}", "agent")
    try:
        first_hashes = first["initial_hashes"]
        second_hashes = second["initial_hashes"]
        first_workspace = Path(str(first["workspace"]))
        forbidden = {"oracle", "hidden_tests", "grader"}
        visible_paths = {path.name.lower() for path in first_workspace.rglob("*") if path.is_dir()}
        prompt = Path(str(first["prompt_path"])).read_text(encoding="utf-8").lower()
        isolation_ok = not (visible_paths & forbidden) and not any(
            marker in prompt for marker in ("hidden_tests", "test_hidden.py", "/oracle", "\\oracle")
        )
        root_layout_ok = (first_workspace / "tests").is_dir() and not (
            first_workspace / "project"
        ).exists()
        return {
            "same_initial_hashes": first_hashes == second_hashes,
            "same_workspace_fingerprint": (
                first.get("workspace_fingerprint") == second.get("workspace_fingerprint")
            ),
            "same_external_fixture_fingerprint": (
                first.get("external_fixture_fingerprint")
                == second.get("external_fixture_fingerprint")
            ),
            "same_prompt_fingerprint": (
                first.get("prompt_fingerprint") == second.get("prompt_fingerprint")
            ),
            "same_environment_fingerprint": (
                first.get("environment_fingerprint")
                == second.get("environment_fingerprint")
            ),
            "external_fixture_visible_input": bool(first.get("external_fixture_present")),
            "isolation_ok": isolation_ok,
            "repo_root_layout": root_layout_ok,
            "first_hash_count": len(first_hashes),
            "second_hash_count": len(second_hashes),
        }
    finally:
        cleanup_prepared(first)
        cleanup_prepared(second)


def validate_benchmark(run_id: str) -> dict[str, Any]:
    """执行结构、Oracle 5x、NOP validity、隔离和 fresh-copy 全部 Window A gates。"""

    manifest = load_manifest()
    case_ids = [str(item["id"]) for item in manifest["cases"]]
    structural = validate_manifest()
    oracle_runs: dict[str, list[dict[str, Any]]] = {}
    nop_runs: dict[str, dict[str, Any]] = {}
    fresh_copy: dict[str, dict[str, Any]] = {}
    for case_id in case_ids:
        case, _ = load_case(case_id)
        oracle_runs[case_id] = []
        required = int(case.get("oracle_runs_required", 5))
        for index in range(1, required + 1):
            prepared = invoke_prepare(case_id, f"{run_id}-oracle-{case_id}-{index}", "oracle")
            try:
                oracle_runs[case_id].append(invoke_verify(case_id, prepared))
            finally:
                cleanup_prepared(prepared)
        nop_prepared = invoke_prepare(case_id, f"{run_id}-nop-{case_id}", "nop")
        try:
            nop_runs[case_id] = invoke_verify(case_id, nop_prepared)
        finally:
            cleanup_prepared(nop_prepared)
        fresh_copy[case_id] = validate_fresh_copy(case_id, run_id)

    oracle_5x_ok = all(
        len(runs) == 5 and all(item["final_outcome"] == "PASS" for item in runs)
        for runs in oracle_runs.values()
    )
    public_command_validity = {
        case_id: {
            "oracle_public_pass": all(
                item["verifier"]["public"] == "pass"
                and item["public_test"].get("tests_run", 0) > 0
                for item in runs
            ),
            "nop_public_business_failure": (
                item["verifier"]["public"] == "fail"
                and item["public_test"].get("tests_run", 0) > 0
                and item["public_test"].get("failure_reason") == "test_failure"
            ),
        }
        for case_id, runs in oracle_runs.items()
        for item in [nop_runs[case_id]]
    }
    public_validity_ok = all(
        item["oracle_public_pass"] and item["nop_public_business_failure"]
        for item in public_command_validity.values()
    )
    nop_validity_ok = all(
        item["nop_public_business_failure"] for item in public_command_validity.values()
    )
    isolation_ok = all(
        item["isolation_ok"] and item["repo_root_layout"] for item in fresh_copy.values()
    )
    fresh_copy_ok = all(item["same_initial_hashes"] for item in fresh_copy.values())
    environment_fingerprint_ok = all(
        item["same_workspace_fingerprint"]
        and item["same_external_fixture_fingerprint"]
        and item["same_prompt_fingerprint"]
        and item["same_environment_fingerprint"]
        for item in fresh_copy.values()
    )
    benchmark_valid = bool(
        structural["valid"]
        and oracle_5x_ok
        and public_validity_ok
        and isolation_ok
        and fresh_copy_ok
        and environment_fingerprint_ok
    )
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "benchmark": manifest["name"],
        "execution_mode": EXECUTION_MODE,
        "filesystem_isolated": FILESYSTEM_ISOLATED,
        "benchmark_class": BENCHMARK_CLASS,
        "validated_at": utc_now(),
        "benchmark_valid": benchmark_valid,
        "final_outcome": "PASS" if benchmark_valid else "HARNESS_INVALID",
        "cases": case_ids,
        "case_structure": structural,
        "oracle_5x": {
            case_id: {
                "passes": sum(item["final_outcome"] == "PASS" for item in runs),
                "total": len(runs),
                "all_pass": all(item["final_outcome"] == "PASS" for item in runs),
            }
            for case_id, runs in oracle_runs.items()
        },
        "public_command_validity": public_command_validity,
        "nop": {
            case_id: {
                "final_outcome": item["final_outcome"],
                "expected_fail": item["verifier"]["public"] == "fail",
                "valid_business_failure": public_command_validity[case_id][
                    "nop_public_business_failure"
                ],
                "public": item["public_test"],
            }
            for case_id, item in nop_runs.items()
        },
        "isolation": {
            "oracle_hidden_assets_not_copied": all(
                item["isolation_ok"] for item in fresh_copy.values()
            ),
            "repo_root_layout": isolation_ok,
            "fresh_copy_hashes_match": fresh_copy_ok,
            "environment_fingerprint_match": environment_fingerprint_ok,
            "details": fresh_copy,
        },
        "gates": {
            "case_structure": structural["valid"],
            "oracle_5x": oracle_5x_ok,
            "public_command_validity": public_validity_ok,
            "nop_validity": nop_validity_ok,
            "isolation": isolation_ok,
            "fresh_copy": fresh_copy_ok,
            "environment_fingerprint": environment_fingerprint_ok,
        },
    }
    report_dir = RESULTS_ROOT / run_id
    write_json(report_dir / "benchmark_validation_report.json", report)
    write_json(report_dir / "summary.json", report)
    return report


def print_report(report: dict[str, Any], run_id: str) -> None:
    """输出 Local Development Eval 的简洁 gate 摘要。"""

    print(f"BENCHMARK_VALID: {report['benchmark_valid']}")
    print(f"FINAL_OUTCOME: {report['final_outcome']}")
    print(f"CASES: {', '.join(report['cases'])}")
    print(
        "ORACLE_5X: "
        + ", ".join(
            f"{case_id} {item['passes']}/{item['total']}"
            for case_id, item in report["oracle_5x"].items()
        )
    )
    print(
        "NOP_VALIDITY: "
        + ", ".join(
            f"{case_id} {'PASS' if item['valid_business_failure'] else 'FAIL'}"
            for case_id, item in report["nop"].items()
        )
    )
    print(
        "ISOLATION: "
        f"{'PASS' if report['gates']['isolation'] else 'FAIL'}, "
        f"fresh_hash={'PASS' if report['gates']['fresh_copy'] else 'FAIL'}, "
        f"environment={'PASS' if report['gates']['environment_fingerprint'] else 'FAIL'}"
    )
    print("E02_CLASSIFICATION: historical infra fixture => INFRA_ABORT")
    print(f"FILES_CREATED: {RESULTS_ROOT / run_id}")
    print("EXECUTION_MODE: local")
    print("FILESYSTEM_ISOLATED: false")
    print("BENCHMARK_CLASS: development_eval")
    print("RUNTIME_DIFF: NONE (validation only; no product runtime mutation)")


def main() -> int:
    """解析 run id 并执行完整 benchmark validation。"""

    parser = argparse.ArgumentParser(description="Validate Real-Task Acceptance v2")
    parser.add_argument("--run-id", default="window-a-validation-v2")
    args = parser.parse_args()
    try:
        report = validate_benchmark(args.run_id)
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"validation failed: {exc}", file=sys.stderr)
        return 2
    print_report(report, args.run_id)
    return 0 if report["benchmark_valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
