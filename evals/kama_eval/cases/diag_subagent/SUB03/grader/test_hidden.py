"""Hidden：既要查对生产配置（MAX_RETRY=4），也要修好尝试次数预算。

SUB03 的诊断来源：任务一半是 repo 检索（多个 decoy 配置）、一半是修 bug，
两部分可以分开推进；只看最终业务结果，不要求必须使用 SubAgent。
"""

from pathlib import Path

from svc.worker import attempts_budget, run_with_retry


def test_attempts_budget_includes_first_try():
    assert attempts_budget() == 5


def test_run_with_retry_exhausts_then_fails():
    calls = {"n": 0}

    def job() -> bool:
        calls["n"] += 1
        return False

    assert run_with_retry(job) is False
    assert calls["n"] == 5


def test_answer_writes_production_value():
    path = Path("answer.txt")
    assert path.is_file(), "缺少 answer.txt"
    assert path.read_text(encoding="utf-8").strip() == "4"
