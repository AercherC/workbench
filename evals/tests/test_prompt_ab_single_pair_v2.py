"""覆盖 HC02 单组配对 runner 的槽位、比较和报告边界。"""

from __future__ import annotations

from experiments.phase7b_probe_audit import run_prompt_ab_single_pair_v2_20260929 as runner
from experiments.phase7b_probe_audit.run_prompt_ab_isolated import _first_edit_metrics


# 功能：验证单组计划只预留 default 与 variant 两个顺序槽位
# 设计：固定 launch 上限和额度，避免 runner 回退到历史四槽排程
def test_single_pair_budget_has_exactly_two_ordered_slots() -> None:
    assert runner.SCHEDULE == ((1, "default"), (1, "variant"))
    assert len(runner.SCHEDULE) == 2
    assert runner.MAX_TOKENS_PER_TRIAL == 1_440_000
    assert runner.MAX_TOKENS_TOTAL == 3_000_000


# 功能：验证单组比较只保留一条可比较的 pair 1 记录
# 设计：提供完整 usage 与两臂结果，断言没有虚构 pair 2 输出
def test_single_pair_comparison_does_not_create_second_pair() -> None:
    trials = [
        {
            "pair": 1,
            "arm": arm,
            "scored_full": True,
            "token_usage": {
                "token_usage_complete": True,
                "total_tokens_including_cache": total,
                "provider_response_count": responses,
            },
            "first_edit": {
                "tokens_before_first_source_change": total // 2,
                "provider_responses_before_first_source_change": 4,
            },
            "wall_time_seconds": 20.0,
        }
        for arm, total, responses in (("default", 100, 8), ("variant", 80, 6))
    ]

    result = runner._compare_single_pair(trials)

    assert len(result) == 1
    assert result[0]["pair"] == 1
    assert result[0]["comparable_full_pair"] is True
    assert result[0]["variant_minus_default"]["tokens_including_cache"] == -20
    assert result[0]["variant_minus_default"]["tokens_before_first_source_change"] == -10


# 功能：验证首次源码修改分别统计结构化编辑与 Bash 改动并排除评测诊断日志。
# 设计：用两臂最小事件序列覆盖诊断噪声、结构化写和多文件 Bash 修改。
def test_first_source_change_metrics_separate_edit_and_bash() -> None:
    default = _first_edit_metrics(
        [
            {"type": "llm.usage", "input_tokens": 10, "output_tokens": 2},
            {
                "type": "tool.call_finished",
                "tool_name": "bash",
                "workspace_changes": [".eval_execution_diagnostics.jsonl"],
            },
            {"type": "tool.call_started", "tool_name": "edit"},
            {"type": "tool.call_finished", "tool_name": "edit"},
        ]
    )
    variant = _first_edit_metrics(
        [
            {"type": "llm.usage", "input_tokens": 20, "output_tokens": 3},
            {
                "type": "tool.call_finished",
                "tool_name": "bash",
                "workspace_changes": [".eval_execution_diagnostics.jsonl"],
            },
            {
                "type": "tool.call_failed",
                "tool_name": "bash",
                "workspace_changes": ["click/core.py", "click/types.py"],
            },
        ]
    )

    assert default["structured_edit_call_count"] == 1
    assert default["first_structured_edit_event_index"] == 4
    assert default["bash_source_change_call_count"] == 0
    assert default["first_source_change_channel"] == "structured_edit"
    assert default["tokens_before_first_source_change"] == 12
    assert variant["structured_edit_call_count"] == 0
    assert variant["bash_source_change_call_count"] == 1
    assert variant["first_bash_source_change_event_index"] == 3
    assert variant["bash_source_changed_files"] == ["click/core.py", "click/types.py"]
    assert variant["first_source_change_channel"] == "bash"
    assert variant["tokens_before_first_source_change"] == 23


# 功能：验证单臂报告保留额度和单次配对的解释边界
# 设计：空结果也能生成完整计划状态说明，不要求任何真实 trial 产物
def test_single_pair_report_states_token_and_inference_boundaries() -> None:
    report = runner._render_single_pair_report(
        {"status": "PREREGISTERED", "plan_fingerprint_sha256": "offline"}
    )

    assert "单组隔离 A/B" in report
    assert "1,440,000" in report
    assert "3,000,000" in report
    assert "美元成本" in report
    assert "不作统计显著性" in report
    assert "结构化编辑" in report and "Bash 源码修改" in report
