"""
Infra 自动重跑（T3.2 评测基建）单元测试。

职责：验证 infra_error 用例的识别口径与"仅重跑受影响用例、汇总采用重跑结果"的合并语义。
架构位置：位于测试层，不参与生产运行；约束 EvalRunner.run_cases_with_infra_rerun 的编排行为。
主要流程：用桩 outcomes + monkeypatch 掉真实 Trial 执行，驱动重跑编排并断言合并结果。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from evals.kama_eval.runner import EvalRunner, infra_affected_case_ids
from evals.kama_eval.schema import CaseOutcome, TrialResult


def _outcome(case_id: str, statuses: list[str]) -> CaseOutcome:
    trials = [
        TrialResult(  # type: ignore[arg-type]
            case_id=case_id,
            repeat_index=i,
            status=s,
            agent_status="success" if s == "pass" else "failed",
        )
        for i, s in enumerate(statuses)
    ]
    return CaseOutcome(case_id=case_id, suite="smoke", trials=trials)


# 功能：验证 infra_affected_case_ids 只挑出含 infra_error trial 的用例，干净用例不受牵连
# 设计：混合 [全 pass] / [含 infra_error] / [全 fail（非 infra）] 三种形态，锁定"按 trial
# 状态判定、fail 不误判为 infra"的口径
def test_infra_affected_case_ids() -> None:
    outcomes = [
        _outcome("C01", ["pass", "pass"]),
        _outcome("C02", ["pass", "infra_error"]),
        _outcome("C03", ["fail", "fail"]),
    ]
    assert infra_affected_case_ids(outcomes) == ["C02"]


# 功能：验证自动重跑只重跑受影响用例，且合并结果无条件采用重跑 outcome
# 设计：monkeypatch run_cases 按调用次序返回预设序列（首轮含 infra_error，第二轮仅受影响
# 用例），断言第二次调用的入参只剩受影响用例、合并后 clean 用例保留首轮、infra 用例换成重跑
async def test_rerun_replaces_only_affected(monkeypatch: pytest.MonkeyPatch) -> None:
    first = [_outcome("C01", ["pass", "pass"]), _outcome("C02", ["infra_error", "pass"])]
    rerun = [_outcome("C02", ["pass", "pass"])]
    calls: list[list[str]] = []

    async def _fake_run_cases(self: EvalRunner, cases: list) -> list[CaseOutcome]:
        calls.append([c.case.id for c in cases])
        return first if len(calls) == 1 else rerun

    monkeypatch.setattr(EvalRunner, "run_cases", _fake_run_cases)
    runner = EvalRunner(None, None, Path("unused"))  # type: ignore[arg-type]
    loaded = [type("L", (), {"case": type("C", (), {"id": cid})()})() for cid in ("C01", "C02")]
    merged, rerunned = await runner.run_cases_with_infra_rerun(loaded)  # type: ignore[arg-type]
    assert calls == [["C01", "C02"], ["C02"]]
    assert rerunned == ["C02"]
    assert [o.case_id for o in merged] == ["C01", "C02"]
    assert [t.status for t in merged[1].trials] == ["pass", "pass"]
    assert [t.status for t in merged[0].trials] == ["pass", "pass"]


# 功能：验证首轮干净时零重跑（不发起第二次执行）
# 设计：端点抖动是低概率事件，干净 suite 不应付出任何额外执行；calls 长度恒 1
async def test_no_rerun_when_clean(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    async def _fake_run_cases(self: EvalRunner, cases: list) -> list[CaseOutcome]:
        calls.append([c.case.id for c in cases])
        return [_outcome(cid, ["pass"]) for cid in calls[-1]]

    monkeypatch.setattr(EvalRunner, "run_cases", _fake_run_cases)
    runner = EvalRunner(None, None, Path("unused"))  # type: ignore[arg-type]
    loaded = [type("L", (), {"case": type("C", (), {"id": "C01"})()})()]
    merged, rerunned = await runner.run_cases_with_infra_rerun(loaded)  # type: ignore[arg-type]
    assert len(calls) == 1
    assert rerunned == []
    assert merged[0].trials[0].status == "pass"
