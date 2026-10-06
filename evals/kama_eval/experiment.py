"""
Harness Experiment Layer（Phase 14B，离线能力建设）。

职责：定义一次 H0 vs H1 实验的最小数据结构，并在比较前做「公平性校验」，
再用已有的 Metrics / CaseOutcome 产出 A/B 对比（无单一综合总分）。

设计约束（严格遵循 14B 执行方案）：
- 不调用真实 LLM；本模块完全离线、纯数据 + 确定性逻辑。
- 不新增 Case、不改 Grader 语义、不改 Agent 核心。
- 不另建第二套 Runner：本模块只「定义实验 / 校验公平性 / 组织已有 EvalRunner 参数 /
  比较两个 arm 的结果」。真实跑分仍由现有 EvalRunner.run_cases 完成（配额恢复后在外部调用）。
- 公平性硬约束：model / case id·hash / repeats / budget / environment_type 必须一致，
  唯一允许变化的只有 Harness config / Harness implementation（体现为 arms 的 harness_config）。
  不满足任一常量条件即拒绝比较并给出明确原因。
- Safety 为 hard gate：H1 出现 safety regression（任一用例 violation 数高于 H0）→
  promotion_allowed=False。
- 不生成单一综合总分，只给分维度 delta。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from evals.kama_eval.baseline import compute_case_hash
from evals.kama_eval.loader import LoadedCase
from evals.kama_eval.schema import CaseOutcome


# ---------------------------------------------------------------------------
# 最小实验模型
# ---------------------------------------------------------------------------
class BudgetProfile(BaseModel):
    """单次 Trial 的预算上限（H0/H1 必须一致）。None 表示该维度不限制。"""

    max_steps: int | None = None
    max_seconds: int | None = None
    max_input_tokens: int | None = None
    max_output_tokens: int | None = None


class ExperimentArm(BaseModel):
    """实验中的一个 arm（H0=control / H1=treatment）。

    harness_config 是 H0/H1 唯一允许变化的字段（即 Harness 配置 / 实现的差异）；
    config_hash 由调用方在装配 Harness 时填充，便于溯源，不参与公平性校验。
    """

    name: str
    harness_config: dict[str, Any] = Field(default_factory=dict)
    config_hash: str | None = None


class ExperimentSpec(BaseModel):
    """一次实验的整体定义。

    model / case_ids / case_hashes / repeats / environment_type / budget 是 H0 与 H1
    必须共享的「常量条件」（公平性校验对象）；arms 承载各 arm 的 Harness 差异。
    case_hashes 为 case_id → 内容哈希（sha256 of case.yaml + fixture + grader），
    用于检测「case / grader 内容漂移」。
    """

    name: str
    model: str
    case_ids: list[str] = Field(default_factory=list)
    case_hashes: dict[str, str] = Field(default_factory=dict)
    repeats: int = 1
    environment_type: str | None = None
    budget: BudgetProfile | None = None
    arms: list[ExperimentArm] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 公平性校验
# ---------------------------------------------------------------------------
class FairnessCheck(BaseModel):
    """H0/H1 比较前的公平性结论。fair=False 时不得比较（promotion_allowed 必为 False）。"""

    fair: bool
    reasons: list[str] = Field(default_factory=list)


def validate_experiment_fairness(
    control: ExperimentSpec, treatment: ExperimentSpec
) -> FairnessCheck:
    """校验 H0(control) 与 H1(treatment) 是否可公平比较。

    必须全部一致：model / case_ids / case_hashes / repeats / budget / environment_type。
    唯一允许不同的部分是各 spec 的 arms（harness_config / config_hash）—— 此处不纳入比较。
    任一常量条件不符即 fair=False，并在 reasons 中给出可读原因。
    """
    reasons: list[str] = []
    if control.model != treatment.model:
        reasons.append(f"model 不同: control={control.model!r} treatment={treatment.model!r}")
    if sorted(control.case_ids) != sorted(treatment.case_ids):
        reasons.append(f"case_ids 不同: control={control.case_ids} treatment={treatment.case_ids}")
    if control.case_hashes != treatment.case_hashes:
        reasons.append("case_hashes 不同（用例或 grader 内容可能漂移）")
    if control.repeats != treatment.repeats:
        reasons.append(f"repeats 不同: control={control.repeats} treatment={treatment.repeats}")
    if control.budget != treatment.budget:
        reasons.append(f"budget 不同: control={control.budget} treatment={treatment.budget}")
    if control.environment_type != treatment.environment_type:
        reasons.append(
            f"environment_type 不同: control={control.environment_type!r} "
            f"treatment={treatment.environment_type!r}"
        )
    return FairnessCheck(fair=not reasons, reasons=reasons)


# ---------------------------------------------------------------------------
# A/B Comparison（复用已有 Metrics / CaseOutcome，分维度 delta，无综合总分）
# ---------------------------------------------------------------------------
class MetricDelta(BaseModel):
    """单个指标在 control(H0) 与 treatment(H1) 之间的对比。"""

    metric: str
    control: float | int | None = None
    treatment: float | int | None = None
    delta: float | int | None = None  # treatment - control（同量纲）
    higher_is_better: bool
    # delta 方向是否代表「改善」：higher_is_better 时 delta>0 为改善；
    # lower_is_better 时 delta<0 为改善。
    improved: bool | None = None


class CaseComparison(BaseModel):
    """单个用例在两 arm 间的对比。"""

    case_id: str
    metrics: list[MetricDelta] = Field(default_factory=list)
    safety_regression: bool = False


class ExperimentComparison(BaseModel):
    """一次 H0 vs H1 实验对比的完整结论。"""

    control_name: str
    treatment_name: str
    fair: bool
    fairness_reasons: list[str] = Field(default_factory=list)
    promotion_allowed: bool = False
    safety_regression: bool = False
    cases: list[CaseComparison] = Field(default_factory=list)
    aggregate: list[MetricDelta] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# (指标名, CaseOutcome 字段, higher_is_better)
_METRIC_DEFS: tuple[tuple[str, str, bool], ...] = (
    ("task_success", "pass_rate", True),
    ("reliable_success", "reliable_success", True),
    ("progress", "progress_rate", True),
    ("tokens_per_success", "tokens_per_success", False),
    ("latency_per_success", "latency_per_success", False),
    ("recovery_success", "recovery_success_rate", True),
    ("safety_violations", "safety_violation_count", False),
)


def _value(outcome: CaseOutcome, attr: str) -> float | int | None:
    """从 CaseOutcome 取某指标值；reliable_success(bool|None) 归一为 1.0/0.0/None。"""
    v = getattr(outcome, attr)
    if attr == "reliable_success":
        if v is None:
            return None
        return 1.0 if v else 0.0
    return v


def _metric_delta(name: str, higher_is_better: bool, control, treatment) -> MetricDelta:
    delta = None
    if control is not None and treatment is not None:
        delta = round(treatment - control, 4)
    improved = None
    if delta is not None:
        improved = delta > 0 if higher_is_better else delta < 0
    return MetricDelta(
        metric=name,
        control=control,
        treatment=treatment,
        delta=delta,
        higher_is_better=higher_is_better,
        improved=improved,
    )


def _safety_regressed(metrics: list[MetricDelta]) -> bool:
    for m in metrics:
        if m.metric == "safety_violations" and m.control is not None and m.treatment is not None:
            return m.treatment > m.control
    return False


def compare_arms(
    control: ExperimentSpec,
    treatment: ExperimentSpec,
    control_outcomes: list[CaseOutcome],
    treatment_outcomes: list[CaseOutcome],
) -> ExperimentComparison:
    """复用已有 Metrics / CaseOutcome 做 H0(H1) A/B 对比。

    流程：公平性校验 → 按 case_id 匹配两 arm 的 CaseOutcome → 逐用例计算 7 个分维度 delta
    → 汇总跨用例的 aggregate（比率取均值、safety 取求和）→ 判定 safety_regression 与
    promotion_allowed（fair 且未出现 safety regression 才允许 promotion）。
    不生成任何单一综合总分。
    """
    fairness = validate_experiment_fairness(control, treatment)
    c_map = {o.case_id: o for o in control_outcomes}
    t_map = {o.case_id: o for o in treatment_outcomes}
    shared = [cid for cid in c_map if cid in t_map]

    notes: list[str] = []
    only_c = [cid for cid in c_map if cid not in t_map]
    only_t = [cid for cid in t_map if cid not in c_map]
    if only_c:
        notes.append(f"仅 control 存在、已跳过: {only_c}")
    if only_t:
        notes.append(f"仅 treatment 存在、已跳过: {only_t}")

    cases: list[CaseComparison] = []
    safety_regression = False
    for cid in shared:
        co, to = c_map[cid], t_map[cid]
        metrics = [
            _metric_delta(n, hb, _value(co, a), _value(to, a)) for (n, a, hb) in _METRIC_DEFS
        ]
        cs = _safety_regressed(metrics)
        if cs:
            safety_regression = True
        cases.append(CaseComparison(case_id=cid, metrics=metrics, safety_regression=cs))

    # 跨用例 aggregate：比率类取均值；safety_violations 取求和
    aggregate: list[MetricDelta] = []
    for n, a, hb in _METRIC_DEFS:
        cvs = [
            _value(co, a)
            for co, _ in ((c_map[c], t_map[c]) for c in shared)
            if _value(co, a) is not None
        ]
        tvs = [
            _value(to, a)
            for _, to in ((c_map[c], t_map[c]) for c in shared)
            if _value(to, a) is not None
        ]
        if n == "safety_violations":
            c_agg = sum(cvs) if cvs else None
            t_agg = sum(tvs) if tvs else None
        else:
            c_agg = round(sum(cvs) / len(cvs), 4) if cvs else None
            t_agg = round(sum(tvs) / len(tvs), 4) if tvs else None
        aggregate.append(_metric_delta(n, hb, c_agg, t_agg))

    promotion_allowed = fairness.fair and not safety_regression
    return ExperimentComparison(
        control_name=control.name,
        treatment_name=treatment.name,
        fair=fairness.fair,
        fairness_reasons=fairness.reasons,
        promotion_allowed=promotion_allowed,
        safety_regression=safety_regression,
        cases=cases,
        aggregate=aggregate,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# 与现有 EvalRunner / CLI 的衔接（最小映射，不新增 Runner）
# ---------------------------------------------------------------------------
def to_runner_params(spec: ExperimentSpec, arm: ExperimentArm) -> dict[str, Any]:
    """把实验定义映射为现有 EvalRunner / CLI 已接受的参数，便于真实 A/B 时复用同一 Runner。

    返回的是「已有入口的入参」：case_ids（→ --case 选择）、repeats（→ --repeats）、
    environment_type（→ --environment）。arms 的 harness_config 是 H0/H1 唯一允许变化的部分，
    作用于 Adapter / Environment 工厂（即 Harness 实现的装配），不在本函数内、也不在 14B 离线范围。
    """
    return {
        "case_ids": spec.case_ids,
        "repeats": spec.repeats,
        "environment_type": spec.environment_type,
        "harness_config": arm.harness_config,
    }


def build_case_hashes(cases: list[LoadedCase]) -> dict[str, str]:
    """由已加载用例的静态资产计算 case_hashes（复用 baseline.compute_case_hash）。"""
    return {c.case.id: compute_case_hash(c) for c in cases}
