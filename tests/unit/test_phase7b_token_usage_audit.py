"""Phase 7B 离线 token manifest 审计的定向测试。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from scripts.phase7b_token_usage_audit import ManifestAuditError, audit_manifest, render_audit


def _write_manifest(tmp_path: Path, trials: list[dict[str, Any]]) -> Path:
    """创建仅供离线测试使用的临时 batch manifest。"""
    path = tmp_path / "budgeted_batch_manifest.json"
    path.write_text(json.dumps({"trials": trials}), encoding="utf-8")
    return path


def _trial(
    *,
    case_id: str,
    score_status: str,
    classification: str,
    usage: dict[str, Any],
) -> dict[str, Any]:
    """构造一个显式已启动的试测记录。"""
    return {
        "case_id": case_id,
        "trial_launched": True,
        "score_status": score_status,
        "classification": classification,
        "usage": usage,
    }


def test_complete_full_and_unscored_cost_both_enter_batch_tokens_per_full(
    tmp_path: Path,
) -> None:
    """完整批次的 tokens_per_FULL 纳入已评分成功与未评分 trial 的支出。"""
    path = _write_manifest(
        tmp_path,
        [
            _trial(
                case_id="HC01",
                score_status="SCORED",
                classification="FULL",
                usage={
                    "input_tokens": 1,
                    "output_tokens": 2,
                    "cache_read_tokens": 3,
                    "cache_creation_tokens": 4,
                    "total_tokens_including_cache": 10,
                    "token_usage_complete": True,
                },
            ),
            _trial(
                case_id="HC02",
                score_status="NOT_SCORED",
                classification="EVALUATION_LIMIT",
                usage={
                    "input_tokens": 10,
                    "output_tokens": 20,
                    "cache_read_tokens": 30,
                    "cache_creation_tokens": 40,
                    "total_tokens_including_cache": 100,
                    "token_usage_complete": True,
                },
            ),
            _trial(
                case_id="HC03",
                score_status="SCORED",
                classification="PARTIAL",
                usage={
                    "input_tokens": 1,
                    "output_tokens": 1,
                    "cache_read_tokens": 1,
                    "cache_creation_tokens": 1,
                    "total_tokens_including_cache": 4,
                    "token_usage_complete": True,
                },
            ),
        ],
    )

    result = audit_manifest(path)

    assert result.launched_count == 3
    assert result.scored_full_count == 1
    assert result.scored_non_full_count == 1
    assert result.not_scored_count == 1
    assert result.total_tokens == 114
    assert result.tokens_per_full == 114.0
    assert result.result_subtotals["NOT_SCORED"].complete_usage_tokens == 100
    assert result.result_subtotals["SCORED/non-FULL"].complete_usage_tokens == 4


def test_incomplete_usage_keeps_batch_total_unknown_without_zero_filling_missing_parts(
    tmp_path: Path,
) -> None:
    """缺失分项不补零，且任一不完整 trial 都令整批总量未知。"""
    path = _write_manifest(
        tmp_path,
        [
            _trial(
                case_id="HC01",
                score_status="SCORED",
                classification="FULL",
                usage={
                    "input_tokens": 1,
                    "output_tokens": 2,
                    "cache_read_tokens": 3,
                    "cache_creation_tokens": 4,
                    "total_tokens_including_cache": 10,
                    "token_usage_complete": True,
                },
            ),
            _trial(
                case_id="HC11",
                score_status="NOT_SCORED",
                classification="INFRA_ABORT",
                usage={
                    "input_tokens": 5,
                    "cache_read_tokens": 3,
                    "token_usage_complete": False,
                },
            ),
        ],
    )

    result = audit_manifest(path)

    assert result.total_tokens is None
    assert result.complete_usage_subtotal == 10
    assert result.observed_tokens_lower_bound == 10
    assert result.tokens_per_full is None
    assert result.incomplete_trial_ids == ("HC11",)
    assert result.result_subtotals["NOT_SCORED"].complete_usage_tokens == 0
    assert result.result_subtotals["NOT_SCORED"].incomplete_usage_trials == 1
    assert "NOT_SCORED: 1 条, 完整用量小计=未知" in render_audit(result)


def test_batch_without_full_has_no_tokens_per_full_denominator(tmp_path: Path) -> None:
    """没有 FULL 的完整批次保留实际总量，但效率分母显示为 N/A。"""
    path = _write_manifest(
        tmp_path,
        [
            _trial(
                case_id="HC02",
                score_status="NOT_SCORED",
                classification="EVALUATION_LIMIT",
                usage={
                    "input_tokens": 2,
                    "output_tokens": 3,
                    "cache_read_tokens": 4,
                    "cache_creation_tokens": 1,
                    "total_tokens_including_cache": 10,
                    "token_usage_complete": True,
                },
            )
        ],
    )

    result = audit_manifest(path)

    assert result.scored_full_count == 0
    assert result.total_tokens == 10
    assert result.tokens_per_full is None


def test_component_sum_must_match_declared_total(tmp_path: Path) -> None:
    """四个用量分项与 manifest 总量不一致时拒绝给出审计结论。"""
    path = _write_manifest(
        tmp_path,
        [
            _trial(
                case_id="HC01",
                score_status="SCORED",
                classification="FULL",
                usage={
                    "input_tokens": 1,
                    "output_tokens": 2,
                    "cache_read_tokens": 3,
                    "cache_creation_tokens": 4,
                    "total_tokens_including_cache": 9,
                    "token_usage_complete": True,
                },
            )
        ],
    )

    with pytest.raises(ManifestAuditError, match="不一致"):
        audit_manifest(path)
