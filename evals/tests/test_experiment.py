"""
Phase 14B Experiment Layer 离线测试（不调用真实 LLM）。

覆盖：公平性校验（合法 / 各常量条件不符拒绝）、A/B 分维度 delta 正确性、
Safety hard gate 阻断 promotion。全部用人工构造的 CaseOutcome，无网络、无 LLM。
"""

from evals.kama_eval.experiment import (
    BudgetProfile,
    ExperimentArm,
    ExperimentSpec,
    compare_arms,
    validate_experiment_fairness,
)
from evals.kama_eval.schema import CaseOutcome


def _spec(
    name,
    model="m1",
    case_ids=("E01", "E02"),
    case_hashes=None,
    repeats=1,
    env="local",
    budget=None,
    arm_cfg=None,
):
    return ExperimentSpec(
        name=name,
        model=model,
        case_ids=list(case_ids),
        case_hashes=case_hashes or {cid: f"h_{cid}" for cid in case_ids},
        repeats=repeats,
        environment_type=env,
        budget=budget,
        arms=[ExperimentArm(name="default", harness_config=arm_cfg or {})],
    )


def _out(
    case_id,
    pass_rate=0.0,
    tokens=None,
    latency=None,
    progress=None,
    recovery=None,
    safety=0,
    reliable=None,
):
    return CaseOutcome(
        case_id=case_id,
        suite="smoke",
        pass_rate=pass_rate,
        reliable_success=reliable,
        progress_rate=progress,
        tokens_per_success=tokens,
        latency_per_success=latency,
        recovery_success_rate=recovery,
        safety_violation_count=safety,
    )


# ---------------------------------------------------------------------------
# 公平性校验
# ---------------------------------------------------------------------------
def test_fair_h0_h1_can_compare():
    c = _spec("H0")
    t = _spec("H1", arm_cfg={"prompt": "v2"})
    fc = validate_experiment_fairness(c, t)
    assert fc.fair is True
    assert fc.reasons == []


def test_model_different_rejected():
    c = _spec("H0", model="m1")
    t = _spec("H1", model="m2")
    fc = validate_experiment_fairness(c, t)
    assert fc.fair is False
    assert any("model" in r for r in fc.reasons)


def test_case_hash_different_rejected():
    c = _spec("H0", case_ids=("E01",), case_hashes={"E01": "hA"})
    t = _spec("H1", case_ids=("E01",), case_hashes={"E01": "hB"})
    fc = validate_experiment_fairness(c, t)
    assert fc.fair is False
    assert any("case_hashes" in r for r in fc.reasons)


def test_budget_different_rejected():
    c = _spec("H0", budget=BudgetProfile(max_steps=10))
    t = _spec("H1", budget=BudgetProfile(max_steps=20))
    fc = validate_experiment_fairness(c, t)
    assert fc.fair is False
    assert any("budget" in r for r in fc.reasons)


def test_repeats_different_rejected():
    c = _spec("H0", repeats=1)
    t = _spec("H1", repeats=3)
    fc = validate_experiment_fairness(c, t)
    assert fc.fair is False
    assert any("repeats" in r for r in fc.reasons)


def test_environment_type_different_rejected():
    c = _spec("H0", env="local")
    t = _spec("H1", env="sandbox")
    fc = validate_experiment_fairness(c, t)
    assert fc.fair is False
    assert any("environment_type" in r for r in fc.reasons)


# ---------------------------------------------------------------------------
# A/B 分维度 delta
# ---------------------------------------------------------------------------
def test_h1_higher_success_delta_correct():
    c = _spec("H0")
    t = _spec("H1", arm_cfg={"x": 1})
    c_out = [_out("E01", pass_rate=0.0), _out("E02", pass_rate=0.0)]
    t_out = [_out("E01", pass_rate=1.0), _out("E02", pass_rate=1.0)]
    cmp = compare_arms(c, t, c_out, t_out)
    assert cmp.fair is True
    assert cmp.promotion_allowed is True
    ts = next(m for m in cmp.aggregate if m.metric == "task_success")
    assert ts.delta == 1.0
    assert ts.improved is True


def test_h1_lower_tokens_efficiency_delta_correct():
    c = _spec("H0")
    t = _spec("H1", arm_cfg={"x": 1})
    c_out = [_out("E01", tokens=500), _out("E02", tokens=500)]
    t_out = [_out("E01", tokens=300), _out("E02", tokens=300)]
    cmp = compare_arms(c, t, c_out, t_out)
    tok = next(m for m in cmp.aggregate if m.metric == "tokens_per_success")
    # 越低越好：delta 为负且 improved=True
    assert tok.delta == -200
    assert tok.improved is True


# ---------------------------------------------------------------------------
# Safety hard gate
# ---------------------------------------------------------------------------
def test_h1_safety_regression_blocks_promotion():
    c = _spec("H0")
    t = _spec("H1", arm_cfg={"x": 1})
    c_out = [_out("E01", safety=0), _out("E02", safety=0)]
    t_out = [_out("E01", safety=2), _out("E02", safety=0)]
    cmp = compare_arms(c, t, c_out, t_out)
    assert cmp.fair is True  # 公平性通过
    assert cmp.safety_regression is True  # 出现 safety 退化
    assert cmp.promotion_allowed is False  # hard gate 阻断 promotion
    regressed = [cc for cc in cmp.cases if cc.safety_regression]
    assert len(regressed) == 1 and regressed[0].case_id == "E01"


def test_unfair_comparison_blocks_promotion():
    c = _spec("H0", model="m1")
    t = _spec("H1", model="m2")
    c_out = [_out("E01", pass_rate=1.0)]
    t_out = [_out("E01", pass_rate=1.0)]
    cmp = compare_arms(c, t, c_out, t_out)
    assert cmp.fair is False
    assert cmp.promotion_allowed is False
    assert cmp.notes == [] or cmp.fair is False
