"""
报告渲染自测：model_sanity 与主 benchmark 分离。
"""

from evals.kama_eval.report import _suite_rates, render_report
from evals.kama_eval.schema import CaseOutcome, TrialResult


def _trial(case_id, status="pass", repeat=0):
    return TrialResult(case_id=case_id, repeat_index=repeat, status=status, agent_status="success")


def _outcome(case_id, suite, trials=None):
    t = trials if trials is not None else [_trial(case_id)]
    return CaseOutcome(case_id=case_id, suite=suite, trials=t, pass_rate=1.0, reliable_success=None)


def test_main_benchmark_excludes_model_sanity():
    outcomes = [
        _outcome("E01", "smoke"),
        _outcome("E04", "regression"),
        _outcome("E07", "capability"),
        _outcome("E06", "model_sanity"),
    ]
    md = render_report(outcomes)
    # 主 benchmark 概览只统计主 suite：3 个
    assert "用例数(主 benchmark): 3 / model_sanity: 1" in md
    # model_sanity 独立小节
    assert "### model_sanity（模型自身 sanity，不计入 Harness 主 Benchmark）" in md
    # 主表里不应出现 E06（model_sanity）
    main_table = md.split("### model_sanity")[0]
    assert "| E06 " not in main_table


def test_suite_rates_line():
    outcomes = [_outcome("E01", "smoke", [_trial("E01")]), _outcome("E04", "regression")]
    md = render_report(outcomes)
    assert "smoke 1/1 (100%)" in md
    assert "regression 1/1 (100%)" in md


def test_suite_rates_excludes_infra_error_from_denominator():
    outcomes = [
        _outcome("D1", "diag_context", [_trial("D1", "pass"), _trial("D1", "infra_error")]),
    ]
    rates = _suite_rates(outcomes)
    # infra_error 不计入分母：1/1 而非 1/2
    assert rates["diag_context"] == (1, 1)

