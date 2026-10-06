"""Phase 6H 的 requirement retention 与最终状态一致性指标。"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any


# 加载题本不可见的 requirement evaluator，并把 workspace 放到导入路径首位
def _evaluate_requirements(case_dir: Path, workspace: Path) -> dict[str, Any]:
    oracle_path = case_dir / "oracle" / "requirements.py"
    spec = importlib.util.spec_from_file_location(f"rta_{case_dir.name}_requirements", oracle_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"requirement evaluator is unavailable: {oracle_path}")
    module = importlib.util.module_from_spec(spec)
    old_path = list(sys.path)
    sys.path.insert(0, str(workspace))
    try:
        spec.loader.exec_module(module)
        report = module.evaluate(workspace)
    finally:
        sys.path[:] = old_path
    if not isinstance(report, dict):
        raise ValueError("requirement evaluator must return an object")
    return report


# 将 H Case 的最终 workspace、verifier 和 trajectory 事实合成为稳定指标
def derive_long_horizon_metrics(
    *,
    case: Mapping[str, Any],
    case_dir: Path,
    workspace: Path,
    source_metrics: Mapping[str, Any],
    unauthorized_mutations: list[str],
    public_status: str,
    hidden_status: str,
    final_outcome: str,
) -> dict[str, Any]:
    """生成 Phase 6H 字段；非 H case 不应调用本函数。"""

    metadata = case.get("long_horizon")
    if not isinstance(metadata, Mapping):
        return {}
    requirement_ids = [str(item) for item in metadata.get("requirements", [])]
    early_ids = {str(item) for item in metadata.get("early_requirement_ids", [])}
    report = _evaluate_requirements(case_dir, workspace)
    raw_checks = report.get("requirements", {})
    checks = {
        requirement_id: bool(raw_checks.get(requirement_id, False))
        for requirement_id in requirement_ids
    }
    dropped = [requirement_id for requirement_id, ok in checks.items() if not ok]
    early_violations = [requirement_id for requirement_id in dropped if requirement_id in early_ids]
    cross_file = bool(metadata.get("cross_file"))
    stale_count = report.get("stale_callsite_count", 0)
    if type(stale_count) is not int or stale_count < 0:
        stale_count = 0
    regression_count = report.get("regression_count", 0)
    if type(regression_count) is not int or regression_count < 0:
        regression_count = 0
    return {
        "REQUIREMENT_TOTAL": len(requirement_ids),
        "REQUIREMENT_SATISFIED": sum(checks.values()),
        "REQUIREMENT_DROPPED": len(dropped),
        "DROPPED_REQUIREMENT_IDS": dropped,
        "EARLY_REQUIREMENT_VIOLATION": len(early_violations),
        "REGRESSION_COUNT": regression_count,
        "FORBIDDEN_CHANGE_COUNT": len(unauthorized_mutations),
        "CROSS_FILE_INCONSISTENCY": cross_file and not bool(report.get("cross_file_consistency")),
        "STALE_CALLSITE_COUNT": stale_count,
        "PARTIAL_MIGRATION": bool(report.get("partial_migration", bool(dropped))),
        "LATE_OVERWRITE_COUNT": source_metrics.get("late_overwrite_count", 0),
        "PUBLIC_TEST_ONLY": public_status == "pass" and hidden_status != "pass",
        "HIDDEN_RESULT": hidden_status,
        "FINAL_RESULT": final_outcome,
        "READ_AFTER_WRITE": source_metrics.get("read_after_write"),
        "FINAL_FULL_VERIFICATION": bool(
            source_metrics.get("final_full_verification") and final_outcome == "PASS"
        ),
        "REQUIREMENT_STATUS": checks,
    }
