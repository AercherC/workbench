"""Phase 7B-R5 metadata、能力覆盖和冻结题本协议自测。"""

from __future__ import annotations

import json
from pathlib import Path

from evals.coding_capability_v1.loader import (
    case_hash,
    discover_hc_v2_dev_cases,
    discover_hc_v2_test_cases,
)
from evals.coding_capability_v1.r5 import audit_hc_v2_metadata, load_hc_v2_metadata

ROOT = Path(__file__).resolve().parents[1]


# 功能：验证 dev manifest 的八题元数据覆盖全部必要字段
# 设计：使用真实冻结 manifest 做 schema 校验，避免测试只验证一个人工构造的最小样例
def test_r5_dev_manifest_has_complete_authoring_metadata() -> None:
    manifest, metadata = load_hc_v2_metadata(ROOT / "hc_v2_dev_manifest.json")
    assert manifest["suite"] == "HC-v2-dev"
    assert len(metadata) == 8
    assert all(item.expert_time_estimate_minutes > 0 for item in metadata.values())
    assert all(item.oracle_strategy and item.verification_strategy for item in metadata.values())


# 功能：验证 test manifest 覆盖 A-F 且不依赖模型 pass/fail 选题
# 设计：把能力覆盖和选择规则作为冻结前的机器 gate，防止正式题本被结果驱动筛选
def test_r5_test_manifest_covers_capability_matrix_without_model_filter() -> None:
    manifest, metadata = load_hc_v2_metadata(ROOT / "hc_v2_test_manifest.json")
    assert manifest["suite"] == "HC-v2-test"
    assert {item.primary_capability for item in metadata.values()} == {"A", "B", "C", "D", "E", "F"}
    assert "no KamaClaude pass/fail filtering" in manifest["selection_rule"]


# 功能：验证真实 dev/test 题本通过 metadata、提示词、证据文件和能力覆盖审查
# 设计：复用正式 audit 函数，并把失败项完整暴露，保证以后新增题目不会绕过 R5 gate
def test_r5_metadata_audit_passes_for_both_suites() -> None:
    dev_manifest, dev_metadata = load_hc_v2_metadata(ROOT / "hc_v2_dev_manifest.json")
    test_manifest, test_metadata = load_hc_v2_metadata(ROOT / "hc_v2_test_manifest.json")
    assert audit_hc_v2_metadata(
        dev_manifest, dev_metadata, discover_hc_v2_dev_cases(), suite="HC-v2-dev"
    ) == []
    assert audit_hc_v2_metadata(
        test_manifest, test_metadata, discover_hc_v2_test_cases(), suite="HC-v2-test"
    ) == []


# 功能：确认正式 manifest 不携带模型运行结果或允许首跑后就地改题的字段
# 设计：只检查冻结边界相关的顶层声明，避免把历史 screening artifact 当作 test suite 证据
def test_r5_test_manifest_marks_formal_run_as_prospective() -> None:
    payload = json.loads((ROOT / "hc_v2_test_manifest.json").read_text(encoding="utf-8"))
    assert payload["purpose"].startswith("Prospective frozen benchmark")
    assert "pass/fail" in payload["selection_rule"]
    assert all("result" not in item for item in payload["cases"])


# 功能：验证仓库内冻结 manifest 的 12 个 case hash 与当前题本字节一致
# 设计：重新计算内容 hash，能在后续有人无意修改 fixture、测试或 oracle 时立即阻止进入 R6
def test_r5_freeze_manifest_matches_case_hashes() -> None:
    payload = json.loads(
        (ROOT / "hc_v2_test_freeze_manifest.json").read_text(encoding="utf-8")
    )
    expected = {item["case_id"]: item for item in payload["cases"]}
    actual = {loaded.case.case_id: case_hash(loaded) for loaded in discover_hc_v2_test_cases()}
    assert actual == {case_id: item["case_hash"] for case_id, item in expected.items()}
    assert len({item["max_steps"] for item in expected.values()}) > 1
    assert len({item["wall_timeout_seconds"] for item in expected.values()}) > 1
