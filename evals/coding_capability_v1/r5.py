"""Phase 7B-R5 的 HC-v2 metadata manifest 与静态一致性校验。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from evals.coding_capability_v1.loader import LoadedCapabilityCase
from evals.coding_capability_v1.schema import HCv2TaskMetadata


class HCv2ManifestError(ValueError):
    """HC-v2 authoring manifest 不满足冻结前约束。"""


# 读取 suite manifest 并校验每道题的作者元数据
def load_hc_v2_metadata(path: Path) -> tuple[dict[str, Any], dict[str, HCv2TaskMetadata]]:
    """读取 suite manifest，并按 case_id 校验全部作者元数据。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        entries = payload["cases"]
        metadata = {
            item["case_id"]: HCv2TaskMetadata.model_validate(item) for item in entries
        }
    except (OSError, KeyError, TypeError, json.JSONDecodeError, ValidationError) as exc:
        raise HCv2ManifestError(f"invalid HC-v2 manifest {path}: {exc}") from exc
    if len(metadata) != len(entries):
        raise HCv2ManifestError(f"duplicate case_id in HC-v2 manifest {path}")
    return payload, metadata


# 检查 suite 元数据与真实题本、预算和能力覆盖一致
def audit_hc_v2_metadata(
    manifest: dict[str, Any],
    metadata: dict[str, HCv2TaskMetadata],
    cases: list[LoadedCapabilityCase],
    *,
    suite: str,
) -> list[str]:
    """检查题本、预算、能力覆盖和反 model-based 筛题声明的一致性。"""
    errors: list[str] = []
    actual = {loaded.case.case_id: loaded for loaded in cases}
    if manifest.get("suite") != suite:
        errors.append(f"suite must be {suite}")
    if set(metadata) != set(actual):
        errors.append(f"manifest/case mismatch: {sorted(set(metadata) ^ set(actual))}")
    selection_rule = str(manifest.get("selection_rule", "")).lower()
    if any(token not in selection_rule for token in ("no", "pass/fail")):
        errors.append("selection_rule must explicitly exclude model pass/fail filtering")

    primary = {item.primary_capability for item in metadata.values()}
    if suite == "HC-v2-test" and primary != {"A", "B", "C", "D", "E", "F"}:
        errors.append(f"HC-v2-test primary capability coverage is {sorted(primary)}")

    for case_id, item in metadata.items():
        loaded = actual.get(case_id)
        if loaded is None:
            continue
        if item.version != loaded.case.version:
            errors.append(f"{case_id}: metadata version does not match case.yaml")
        if not loaded.case.instruction.strip():
            errors.append(f"{case_id}: empty instruction")
        if any(term in loaded.case.instruction.lower() for term in ("hidden test", "oracle patch")):
            errors.append(f"{case_id}: instruction leaks evaluator implementation")
        if not (
            loaded.case.target_tests
            and loaded.case.regression_tests
            and loaded.case.hidden_tests
        ):
            errors.append(f"{case_id}: target/regression/hidden tests are incomplete")
        if not (loaded.case.max_steps > 0 and loaded.case.timeout > 0):
            errors.append(f"{case_id}: budget is not frozen to positive values")
        if not (loaded.case_dir / "DIFFICULTY_RATIONALE.md").is_file():
            errors.append(f"{case_id}: missing DIFFICULTY_RATIONALE.md")
        if not (loaded.case_dir / "provenance.json").is_file():
            errors.append(f"{case_id}: missing provenance.json")
        if any(cap == item.primary_capability for cap in item.secondary_capabilities):
            errors.append(f"{case_id}: primary capability duplicated in secondary list")
    return errors


# 合并作者元数据、预算与内容哈希形成冻结题目记录
def build_freeze_case(
    loaded: LoadedCapabilityCase,
    metadata: HCv2TaskMetadata,
    case_digest: str,
) -> dict[str, Any]:
    """把题本哈希、作者元数据和冻结预算合并成 manifest case 记录。"""
    return {
        **metadata.model_dump(),
        "case_hash": case_digest,
        "category": loaded.case.category,
        "difficulty": loaded.case.difficulty,
        "max_steps": loaded.case.max_steps,
        "wall_timeout_seconds": loaded.case.timeout,
        "provider_attempt_timeout_seconds": loaded.case.provider_attempt_timeout_seconds,
        "provider_stream_idle_timeout_seconds": loaded.case.provider_stream_idle_timeout_seconds,
        "target_tests": loaded.case.target_tests,
        "regression_tests": loaded.case.regression_tests,
        "hidden_tests": loaded.case.hidden_tests,
        "protected_paths": loaded.case.protected_paths,
    }
