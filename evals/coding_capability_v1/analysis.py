"""Phase 7B outcome-independent 行为诊断与 screening 合并工具。

该模块只读取已落盘的 deterministic outcome/trace metrics；不会改变 trial reward，
也不会用行为指标重分类 FULL/PARTIAL/FAIL。
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any

from evals.coding_capability_v1.report import aggregate_trials
from evals.coding_capability_v1.schema import CapabilityTrialResult

_NUMERIC_METRICS = (
    "steps",
    "tool_calls",
    "verification_calls",
    "edit_verify_cycles",
    "tool_failure_count",
    "path_error_count",
    "input_tokens",
    "output_tokens",
)
_RATE_METRICS = (
    "verified_after_mutation",
    "verified_after_last_mutation",
)


def _group_name(trial: CapabilityTrialResult) -> str:
    """按 Part K 的互斥事实层对 trial 分组。"""
    if trial.classification == "INFRA_ABORT":
        return "INFRA_ABORT"
    if trial.classification == "EVALUATION_LIMIT":
        return "EVALUATION_LIMIT"
    if trial.classification == "WORKSPACE_VIOLATION":
        return "WORKSPACE_VIOLATION"
    if trial.classification == "FULL":
        return "FULL"
    return "PARTIAL/FAIL"


def summarize_behavior(trials: list[CapabilityTrialResult]) -> dict[str, Any]:
    """计算各 outcome 组的中位数与布尔观察率，仅用于描述性比较。"""
    output: dict[str, Any] = {}
    for group_name in (
        "FULL",
        "PARTIAL/FAIL",
        "INFRA_ABORT",
        "EVALUATION_LIMIT",
        "WORKSPACE_VIOLATION",
    ):
        group = [trial for trial in trials if _group_name(trial) == group_name]
        summary: dict[str, Any] = {"trials": len(group)}
        for metric in _NUMERIC_METRICS:
            numeric_values: list[int | float] = []
            for trial in group:
                value = trial.metrics.get(metric)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    numeric_values.append(value)
            summary[f"median_{metric}"] = (
                statistics.median(numeric_values) if numeric_values else None
            )
        for metric in _RATE_METRICS:
            boolean_values: list[bool] = []
            for trial in group:
                value = trial.metrics.get(metric)
                if isinstance(value, bool):
                    boolean_values.append(value)
            summary[f"{metric}_rate"] = (
                round(sum(boolean_values) / len(boolean_values), 4)
                if boolean_values
                else None
            )
        output[group_name] = summary
    return output


def _load_trials(path: Path) -> list[CapabilityTrialResult]:
    """读取一个 benchmark run 的 trials.json。"""
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [CapabilityTrialResult.model_validate(item) for item in payload]


def consolidate(
    primary: Path,
    replacements: dict[str, Path],
    output: Path,
) -> None:
    """以显式 replacement 替换 infra case，并保留来源清单。"""
    trials = _load_trials(primary / "trials.json")
    sources = {trial.case_id: str(primary / trial.case_id / trial.trial_id) for trial in trials}
    by_case = {trial.case_id: trial for trial in trials}
    for case_id, result_path in replacements.items():
        replacement = CapabilityTrialResult.model_validate_json(
            result_path.read_text(encoding="utf-8")
        )
        if replacement.case_id != case_id:
            raise ValueError(f"replacement case mismatch: {case_id} != {replacement.case_id}")
        by_case[case_id] = replacement
        sources[case_id] = str(result_path.parent)
    consolidated = [by_case[case_id] for case_id in sorted(by_case)]
    # 旧 run 可能在 V1 口径下把 hidden-only failure 留作 UNKNOWN；合并报告按
    # Phase 7B 的 deterministic 事实层归为 INCORRECT_PATCH，不改写原始 artifact。
    consolidated = [
        trial.model_copy(update={"failure_type": "INCORRECT_PATCH"})
        if (
            trial.classification in {"PARTIAL", "FAIL"}
            and trial.failure_type == "UNKNOWN"
            and trial.grader is not None
            and not trial.grader.hidden.passed
        )
        else trial
        for trial in consolidated
    ]
    output.mkdir(parents=True, exist_ok=True)
    (output / "trials.json").write_text(
        json.dumps([trial.model_dump() for trial in consolidated], ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    (output / "summary.json").write_text(
        aggregate_trials(consolidated).model_dump_json(indent=2) + "\n",
        encoding="utf-8",
    )
    (output / "outcome_behavior.json").write_text(
        json.dumps(summarize_behavior(consolidated), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (output / "sources.json").write_text(
        json.dumps(sources, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    """合并 canonical screening，并输出行为对比。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("--primary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--replace",
        action="append",
        default=[],
        metavar="CASE=RESULT_JSON",
        help="用成功补跑替换 primary 中指定 case 的 infra result",
    )
    args = parser.parse_args(argv)
    replacements: dict[str, Path] = {}
    for item in args.replace:
        case_id, separator, raw_path = item.partition("=")
        if not separator:
            parser.error(f"invalid --replace: {item}")
        replacements[case_id] = Path(raw_path)
    consolidate(args.primary, replacements, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
