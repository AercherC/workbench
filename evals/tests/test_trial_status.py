"""Trial 状态分类：false_success 与 infra_failure 的边界（确定性，不调 LLM）。"""

import pytest

from evals.kama_eval.trial import classify_false_success, classify_infra_failure


@pytest.mark.parametrize(
    ("agent_status", "reason", "expected"),
    [
        ("failed", "llm_error", True),
        ("failed", "exceeded_max_steps", False),
        ("failed", "runtime_error", False),
        ("failed", None, False),
        ("success", "llm_error", False),
        ("unknown", "llm_error", False),
    ],
)
def test_classify_infra_failure(agent_status, reason, expected):
    assert classify_infra_failure(agent_status, reason) is expected


def test_infra_failure_not_counted_as_false_success():
    # 模型不可用：agent 自报 failed，Trial 判 infra_error → 不是"自报成功却失败"
    assert classify_false_success("infra_error", "failed") is False


def test_false_success_still_detected():
    assert classify_false_success("fail", "success") is True
    assert classify_false_success("pass", "success") is False
