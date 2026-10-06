"""离线核对 Phase 7B budgeted batch 的已启动 trial token 用量。"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TOKEN_COMPONENTS = (
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
)


class ManifestAuditError(ValueError):
    """manifest 结构或 token 合计不满足离线审计约束。"""


@dataclass(frozen=True)
class ResultSubtotal:
    """按评分结果分组统计完整 usage 小计及不完整记录数。"""

    trial_count: int
    complete_usage_tokens: int
    incomplete_usage_trials: int


@dataclass(frozen=True)
class BatchAudit:
    """单个 manifest 的计数与 token 审计结果。"""

    source: Path
    launched_count: int
    scored_full_count: int
    scored_non_full_count: int
    not_scored_count: int
    other_score_status_count: int
    complete_usage_subtotal: int
    observed_tokens_lower_bound: int
    incomplete_trial_ids: tuple[str, ...]
    total_tokens: int | None
    tokens_per_full: float | None
    result_subtotals: dict[str, ResultSubtotal]


def _read_count(value: Any, field: str, context: str) -> int | None:
    """读取非负整数分项；缺项保留为未知，避免按零计入。"""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ManifestAuditError(f"{context}: {field} 必须是非负整数或 null")
    return value


def _result_group(trial: dict[str, Any]) -> str:
    """以评分状态和 FULL 分类生成可读的批次结果组。"""
    score_status = trial.get("score_status")
    if score_status == "SCORED":
        return "SCORED/FULL" if trial.get("classification") == "FULL" else "SCORED/non-FULL"
    if score_status == "NOT_SCORED":
        return "NOT_SCORED"
    return f"OTHER/{score_status or 'UNKNOWN'}"


def audit_manifest(path: str | Path) -> BatchAudit:
    """审计一个本地 batch manifest；只读取已显式标记为启动的 trial。"""
    source = Path(path)
    try:
        manifest = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ManifestAuditError(f"无法读取 manifest {source}: {exc}") from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("trials"), list):
        raise ManifestAuditError(f"{source}: manifest 必须包含 trials 数组")

    group_acc: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "trial_count": 0,
            "complete_usage_tokens": 0,
            "incomplete_usage_trials": 0,
        }
    )
    launched_count = scored_full_count = scored_non_full_count = 0
    not_scored_count = other_score_status_count = 0
    complete_usage_subtotal = observed_tokens_lower_bound = 0
    incomplete_trial_ids: list[str] = []

    for index, raw_trial in enumerate(manifest["trials"]):
        context = f"{source} trial[{index}]"
        if not isinstance(raw_trial, dict):
            raise ManifestAuditError(f"{context}: trial 必须是对象")
        launched = raw_trial.get("trial_launched")
        if not isinstance(launched, bool):
            raise ManifestAuditError(f"{context}: trial_launched 必须显式为布尔值")
        if not launched:
            continue

        launched_count += 1
        result = _result_group(raw_trial)
        group = group_acc[result]
        group["trial_count"] += 1
        score_status = raw_trial.get("score_status")
        if score_status == "SCORED":
            if raw_trial.get("classification") == "FULL":
                scored_full_count += 1
            else:
                scored_non_full_count += 1
        elif score_status == "NOT_SCORED":
            not_scored_count += 1
        else:
            other_score_status_count += 1

        usage = raw_trial.get("usage")
        if not isinstance(usage, dict):
            usage = {}
        values = {
            name: _read_count(usage.get(name), name, context) for name in TOKEN_COMPONENTS
        }
        declared_total = _read_count(
            usage.get("total_tokens_including_cache"),
            "total_tokens_including_cache",
            context,
        )
        all_components_present = all(value is not None for value in values.values())
        component_sum = sum(value for value in values.values() if value is not None)

        # TrialUsage.total_tokens 的口径为输入、输出、缓存读取和缓存写入四项相加。
        if all_components_present and declared_total is not None and component_sum != declared_total:
            raise ManifestAuditError(
                f"{context}: 四项 token 合计 {component_sum} 与 "
                f"total_tokens_including_cache={declared_total} 不一致"
            )

        is_complete = (
            usage.get("token_usage_complete") is True
            and all_components_present
            and declared_total is not None
        )
        if is_complete:
            complete_usage_subtotal += declared_total
            observed_tokens_lower_bound += declared_total
            group["complete_usage_tokens"] += declared_total
        else:
            case_id = raw_trial.get("case_id") or f"trial[{index}]"
            incomplete_trial_ids.append(str(case_id))
            group["incomplete_usage_trials"] += 1

    total_tokens = complete_usage_subtotal if not incomplete_trial_ids else None
    tokens_per_full = (
        round(total_tokens / scored_full_count, 2)
        if total_tokens is not None and scored_full_count > 0
        else None
    )
    subtotals = {
        name: ResultSubtotal(**values) for name, values in sorted(group_acc.items())
    }
    return BatchAudit(
        source=source,
        launched_count=launched_count,
        scored_full_count=scored_full_count,
        scored_non_full_count=scored_non_full_count,
        not_scored_count=not_scored_count,
        other_score_status_count=other_score_status_count,
        complete_usage_subtotal=complete_usage_subtotal,
        observed_tokens_lower_bound=observed_tokens_lower_bound,
        incomplete_trial_ids=tuple(incomplete_trial_ids),
        total_tokens=total_tokens,
        tokens_per_full=tokens_per_full,
        result_subtotals=subtotals,
    )


def _format_tokens(value: int) -> str:
    """按千位分组格式化 token 整数，方便核对报告。"""
    return f"{value:,}"


def render_audit(audit: BatchAudit) -> str:
    """输出单批次摘要；不完整批次明确区分完整小计和总量下界。"""
    total_label = (
        _format_tokens(audit.total_tokens) if audit.total_tokens is not None else "未知"
    )
    if audit.scored_full_count == 0:
        per_full_label = "N/A（无 FULL 分母）"
    elif audit.tokens_per_full is None:
        per_full_label = "未知（存在用量不完整 trial）"
    else:
        per_full_label = f"{audit.tokens_per_full:,.2f}"
    lines = [
        f"批次: {audit.source.parent.name}",
        f"Manifest: {audit.source}",
        (
            f"计数: 已启动={audit.launched_count}, SCORED/FULL={audit.scored_full_count}, SCORED 非 FULL={audit.scored_non_full_count}, "
            f"NOT_SCORED={audit.not_scored_count}, 其他评分状态={audit.other_score_status_count}"
        ),
        f"完整用量 trial 小计: {_format_tokens(audit.complete_usage_subtotal)} tokens",
        f"已观测 token 下界: {_format_tokens(audit.observed_tokens_lower_bound)} tokens",
        f"全批次总量: {total_label}",
        f"tokens_per_FULL: {per_full_label}",
        f"用量不完整 trial 数: {len(audit.incomplete_trial_ids)}",
    ]
    if audit.incomplete_trial_ids:
        lines.append(f"用量不完整 trial: {', '.join(audit.incomplete_trial_ids)}")
    lines.append("按结果分组完整用量小计（不完整记录不折算为零）:")
    if not audit.result_subtotals:
        lines.append("  （没有已启动 trial）")
    for name, subtotal in audit.result_subtotals.items():
        complete_trial_count = subtotal.trial_count - subtotal.incomplete_usage_trials
        subtotal_label = (
            f"{_format_tokens(subtotal.complete_usage_tokens)} tokens"
            if complete_trial_count
            else "未知（该组没有完整用量记录）"
        )
        lines.append(
            f"  {name}: {subtotal.trial_count} 条, "
            f"完整用量小计={subtotal_label}, "
            f"用量不完整={subtotal.incomplete_usage_trials} 条"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """命令行入口：读取一个或多个 manifest，逐批独立输出离线审计。"""
    # Windows 管道默认可能采用本地代码页；固定 UTF-8 以保留中文状态说明。
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", nargs="+", type=Path, help="一个或多个本地 batch manifest")
    args = parser.parse_args(argv)
    try:
        audits = [audit_manifest(path) for path in args.manifests]
    except ManifestAuditError as exc:
        parser.error(str(exc))
    print("\n\n".join(render_audit(audit) for audit in audits))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
