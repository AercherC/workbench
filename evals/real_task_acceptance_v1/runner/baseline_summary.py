"""汇总 E06–E10 的真实 Agent baseline，不改变 outcome taxonomy。"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

try:  # 支持 package import 与直接脚本调用。
    from .common import RESULTS_ROOT, load_case, write_json
except ImportError:  # pragma: no cover - 仅直接脚本入口使用
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from common import RESULTS_ROOT, load_case, write_json


DEFAULT_CASES = ("E06", "E07", "E08", "E09", "E10")
ATTRIBUTION_AXES = (
    "Planning",
    "Exploration",
    "Tool Selection",
    "Coding",
    "Verification",
    "Recovery",
    "Completion",
    "Context Retention",
    "Workspace Hygiene",
)


def _primary_failure(record: dict[str, Any]) -> str:
    """从 verifier 原始维度归纳失败位置；通过时不制造失败解释。"""

    if record.get("final_outcome") == "PASS":
        return "NONE"
    execution_status = record.get("execution", {}).get("status")
    if execution_status in {"infra_interrupted", "runtime_error"}:
        return "Infrastructure" if execution_status == "infra_interrupted" else "Runtime"
    if record.get("workspace_hygiene_failure"):
        return "Workspace Hygiene"
    verifier = record.get("verifier", {})
    if verifier.get("boundary") == "fail":
        return "Boundary"
    if verifier.get("hidden") == "fail":
        return "Hidden contract"
    if verifier.get("public") == "fail":
        return "Public contract"
    return "Unclassified"


def _load_baseline_records(
    results_root: Path,
    run_id: str,
    case_ids: tuple[str, ...],
) -> list[dict[str, Any]]:
    """读取指定 baseline 的完整 result record，缺失时直接报错。"""

    records: list[dict[str, Any]] = []
    for case_id in case_ids:
        result_path = results_root / run_id / case_id / "result.json"
        if not result_path.is_file():
            raise FileNotFoundError(f"missing baseline result: {result_path}")
        result = json.loads(result_path.read_text(encoding="utf-8"))
        case, _ = load_case(case_id)
        result["primary_capability"] = case["primary_capability"]
        result["case_name"] = case["name"]
        records.append(result)
    return records


def summarize_baseline(
    run_id: str,
    *,
    results_root: Path = RESULTS_ROOT,
    case_ids: tuple[str, ...] = DEFAULT_CASES,
) -> dict[str, Any]:
    """生成面向 E06–E10 的 capability baseline 汇总。"""

    records = _load_baseline_records(results_root, run_id, case_ids)
    rows: list[dict[str, Any]] = []
    for record in records:
        metrics = record.get("metrics", {})
        rows.append(
            {
                "case": record["case_id"],
                "outcome": record["final_outcome"],
                "primary_capability": record["primary_capability"],
                "steps": metrics.get("steps"),
                "tool_call_count": metrics.get("tool_call_count"),
                "tool_call_failed_count": metrics.get("tool_call_failed_count"),
                "recovery": record.get("recovery_coverage", "NOT_EXERCISED"),
                "primary_failure": _primary_failure(record),
            }
        )

    outcome_counts = Counter(row["outcome"] for row in rows)
    failed_rows = [row for row in rows if row["outcome"] != "PASS"]
    failure_groups = Counter(row["primary_failure"] for row in failed_rows)
    capability_groups = Counter(row["primary_capability"] for row in failed_rows)
    if not failed_rows:
        cross_case_pattern = "NONE_YET"
        capability_bottleneck = "NONE_YET"
    else:
        cross_case_pattern = "; ".join(
            f"{failure}: {count}" for failure, count in sorted(failure_groups.items())
        )
        repeated_capabilities = [
            capability for capability, count in capability_groups.items() if count >= 2
        ]
        capability_bottleneck = (
            ", ".join(sorted(repeated_capabilities))
            if repeated_capabilities
            else "NONE_YET"
        )

    report: dict[str, Any] = {
        "run_id": run_id,
        "cases": list(case_ids),
        "rows": rows,
        "counts": {
            "PASS": outcome_counts.get("PASS", 0),
            "FAIL_AGENT": outcome_counts.get("FAIL_AGENT", 0),
            "INFRA_ABORT": outcome_counts.get("INFRA_ABORT", 0),
            "FAIL_RUNTIME": outcome_counts.get("FAIL_RUNTIME", 0),
            "HARNESS_INVALID": outcome_counts.get("HARNESS_INVALID", 0),
        },
        "cross_case_failure_pattern": cross_case_pattern,
        "primary_capability_bottleneck": capability_bottleneck,
        "attribution_axes": list(ATTRIBUTION_AXES),
    }
    write_json(results_root / run_id / "baseline_summary.json", report)
    return report


def print_report(report: dict[str, Any]) -> None:
    """输出稳定的表格和 Phase 5A 完成字段。"""

    print(
        "| Case | Outcome | Primary Capability | Steps | Tools | Failed Tools | "
        "Recovery | Primary Failure |"
    )
    print("| --- | --- | --- | ---: | ---: | ---: | --- | --- |")
    for row in report["rows"]:
        print(
            "| {case} | {outcome} | {primary_capability} | {steps} | {tool_call_count} | "
            "{tool_call_failed_count} | {recovery} | {primary_failure} |".format(**row)
        )
    counts = report["counts"]
    print(f"PASS_COUNT: {counts['PASS']}")
    print(f"FAIL_AGENT_COUNT: {counts['FAIL_AGENT']}")
    print(f"INFRA_ABORT_COUNT: {counts['INFRA_ABORT']}")
    print(f"CROSS_CASE_FAILURE_PATTERN: {report['cross_case_failure_pattern']}")
    print(f"PRIMARY_CAPABILITY_BOTTLENECK: {report['primary_capability_bottleneck']}")


def main() -> int:
    """解析 baseline run id 并写入统一汇总。"""

    parser = argparse.ArgumentParser(description="Summarize Phase 5A Agent baseline")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--cases", nargs="+", default=list(DEFAULT_CASES))
    args = parser.parse_args()
    try:
        report = summarize_baseline(args.run_id, case_ids=tuple(args.cases))
    except (FileNotFoundError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"baseline summary failed: {exc}", file=sys.stderr)
        return 2
    print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
