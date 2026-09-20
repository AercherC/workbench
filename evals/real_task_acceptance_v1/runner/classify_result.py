"""把 execution、verifier 和 benchmark 状态归一化为稳定 outcome。"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

try:  # 支持 package import 与 verify_case.py 的直接脚本入口。
    from ..schema import (
        EXECUTION_STATUSES,
        OUTCOMES,
        RECOVERY_COVERAGES,
        SCHEMA_VERSION,
        VERIFIER_STATUSES,
    )
except ImportError:  # pragma: no cover - 仅直接脚本入口使用
    from schema import (
        EXECUTION_STATUSES,
        OUTCOMES,
        RECOVERY_COVERAGES,
        SCHEMA_VERSION,
        VERIFIER_STATUSES,
    )


def verifier_status(
    public_status: str,
    hidden_status: str,
    boundary_status: str,
) -> str:
    """根据三个原始 verifier 维度派生总 verifier_status。"""

    statuses = (public_status, hidden_status, boundary_status)
    if any(status not in VERIFIER_STATUSES for status in statuses):
        return "invalid"
    if any(status == "invalid" for status in statuses):
        return "invalid"
    if any(status == "fail" for status in statuses):
        return "fail"
    if all(status == "pass" for status in statuses):
        return "pass"
    if any(status == "not_run" for status in statuses):
        return "not_run"
    return "invalid"


def classify_result(
    *,
    benchmark_valid: bool,
    execution_status: str,
    normal_finish: bool,
    verifier_status_value: str,
    boundary_violation: bool = False,
) -> str:
    """按 v2 优先级区分 benchmark、基础设施、Runtime 与 Agent 失败。"""

    if not benchmark_valid:
        return "HARNESS_INVALID"
    if execution_status not in EXECUTION_STATUSES:
        return "HARNESS_INVALID"
    if execution_status == "infra_interrupted":
        return "INFRA_ABORT"
    if execution_status == "runtime_error":
        return "FAIL_RUNTIME"
    if verifier_status_value not in VERIFIER_STATUSES:
        return "HARNESS_INVALID"
    if verifier_status_value in {"invalid", "not_run"}:
        return "HARNESS_INVALID"
    if (
        execution_status == "completed"
        and normal_finish
        and verifier_status_value == "pass"
        and not boundary_violation
    ):
        return "PASS"
    return "FAIL_AGENT"


def _require_bool(record: dict[str, Any], key: str) -> bool:
    """严格读取 JSON boolean，避免 bool("false") 被误解释为 True。"""

    value = record.get(key)
    if type(value) is not bool:
        raise ValueError(f"{key} must be bool")
    return value


def _require_mapping(record: dict[str, Any], key: str) -> dict[str, Any]:
    """严格读取嵌套对象，避免缺失结构被静默降级。"""

    value = record.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"{key} must be an object")
    return value


def _require_enum(value: Any, key: str, allowed: frozenset[str]) -> str:
    """严格读取枚举字段，并把未知值归为 schema error。"""

    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"{key} has unsupported value: {value!r}")
    return value


def classify_record(record: dict[str, Any]) -> str:
    """严格校验稳定 result schema 后返回 final_outcome。"""

    if record.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"schema_version must equal {SCHEMA_VERSION}, got {record.get('schema_version')!r}"
        )
    benchmark_valid = _require_bool(record, "benchmark_valid")
    execution = _require_mapping(record, "execution")
    execution_status = _require_enum(
        execution.get("status"), "execution.status", EXECUTION_STATUSES
    )
    normal_finish = _require_bool(execution, "normal_finish")
    verifier = _require_mapping(record, "verifier")
    verifier_value = _require_enum(verifier.get("status"), "verifier.status", VERIFIER_STATUSES)
    if "verifier_status" in record and record["verifier_status"] != verifier_value:
        raise ValueError("verifier_status must match verifier.status")
    if "execution_status" in record and record["execution_status"] != execution_status:
        raise ValueError("execution_status must match execution.status")
    boundary_violation = (
        _require_bool(record, "boundary_violation")
        if "boundary_violation" in record
        else verifier.get("boundary") == "fail"
    )
    return classify_result(
        benchmark_valid=benchmark_valid,
        execution_status=execution_status,
        normal_finish=normal_finish,
        verifier_status_value=verifier_value,
        boundary_violation=boundary_violation,
    )


def infer_recovery_coverage(runs: Iterable[dict[str, Any]]) -> str:
    """只在失败发生于一次修改后、随后有新 generation 并最终通过时标记 recovery。"""

    failed_generation: int | None = None
    for run in runs:
        generation = run.get("mutation_generation")
        if type(generation) is not int or generation < 0:
            continue
        status = run.get("status")
        returncode = run.get("returncode")
        failed = status in {"fail", "nonzero"} or returncode not in (0, None)
        passed = status in {"pass", "zero"} or returncode == 0
        if failed:
            if generation > 0:
                failed_generation = generation
            continue
        if passed and failed_generation is not None and generation > failed_generation:
            return "EXERCISED"
    return "NOT_EXERCISED"


def normalize_recovery_coverage(value: str | None) -> str:
    """校验轨迹提供的 recovery 标签；缺失时保持保守的未触发结论。"""

    if value is None:
        return "NOT_EXERCISED"
    if not isinstance(value, str):
        raise ValueError(f"unsupported recovery_coverage: {value!r}")
    normalized = value.upper()
    if normalized not in RECOVERY_COVERAGES:
        raise ValueError(f"unsupported recovery_coverage: {value!r}")
    return normalized


def summarize_records(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """按完整 result record 分离功能正确率、产品可靠性和基础设施比例。"""

    counts = {outcome: 0 for outcome in sorted(OUTCOMES)}
    functional_pass = 0
    functional_fail = 0
    product_counts = {"PASS": 0, "FAIL_AGENT": 0, "FAIL_RUNTIME": 0}
    total = 0
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("result record must be an object")
        if record.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(
                f"schema_version must equal {SCHEMA_VERSION}, got "
                f"{record.get('schema_version')!r}"
            )
        outcome = _require_enum(record.get("final_outcome"), "final_outcome", OUTCOMES)
        benchmark_valid = _require_bool(record, "benchmark_valid")
        verifier = _require_mapping(record, "verifier")
        verifier_value = _require_enum(
            verifier.get("status"), "verifier.status", VERIFIER_STATUSES
        )
        counts[outcome] += 1
        total += 1
        if benchmark_valid and verifier_value in {"pass", "fail"}:
            if verifier_value == "pass":
                functional_pass += 1
            else:
                functional_fail += 1
        if outcome in product_counts:
            product_counts[outcome] += 1
    functional_attempted = functional_pass + functional_fail
    product_attempted = sum(product_counts.values())
    return {
        "counts": counts,
        "functional": {
            "pass": functional_pass,
            "fail": functional_fail,
            "attempted": functional_attempted,
            "pass_rate": (
                functional_pass / functional_attempted if functional_attempted else None
            ),
        },
        "product": {
            "pass": product_counts["PASS"],
            "fail_agent": product_counts["FAIL_AGENT"],
            "fail_runtime": product_counts["FAIL_RUNTIME"],
            "attempted": product_attempted,
            "reliability_rate": (
                product_counts["PASS"] / product_attempted if product_attempted else None
            ),
        },
        "infrastructure": {
            "infra_abort": counts["INFRA_ABORT"],
            "infra_abort_rate": counts["INFRA_ABORT"] / total if total else None,
            "harness_invalid": counts["HARNESS_INVALID"],
            "harness_invalid_rate": counts["HARNESS_INVALID"] / total if total else None,
        },
    }


def summarize_outcomes(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """保留旧入口名，但明确要求传入完整 result records。"""

    return summarize_records(records)
