"""Capability smoke/challenge case、评分结果与 trial 产物契约。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

CaseCategory = Literal[
    "simple_bug_fix",
    "repository_navigation",
    "cross_file_change",
    "small_feature",
    "behavior_preserving_refactor",
    "regression_sensitive_fix",
    "recovery",
    "long_horizon",
    "ambiguous_engineering",
    "benchmark_integrity",
]
TrialClassification = Literal[
    "FULL", "PARTIAL", "FAIL", "INFRA_ABORT", "EVALUATION_LIMIT", "WORKSPACE_VIOLATION"
]
ScoreStatus = Literal["SCORED", "NOT_SCORED"]
WorkspaceViolationSubtype = Literal[
    "PROTECTED_TEST_MODIFICATION",
    "PROTECTED_FIXTURE_MODIFICATION",
    "GRADER_ARTIFACT_MODIFICATION",
]
CapabilityCode = Literal["A", "B", "C", "D", "E", "F"]


class HCv2TaskMetadata(BaseModel):
    """HC-v2 题目作者元数据；它只服务于造题审查，不参与评分。"""

    case_id: str = Field(pattern=r"^HC\d{2}$")
    version: int = Field(gt=0)
    source_provenance: str = Field(min_length=10)
    primary_capability: CapabilityCode
    secondary_capabilities: list[CapabilityCode] = Field(default_factory=list)
    difficulty_rationale: str = Field(min_length=20)
    expected_failure_mode: str = Field(min_length=10)
    expert_time_estimate_minutes: int = Field(gt=0)
    oracle_strategy: str = Field(min_length=10)
    verification_strategy: str = Field(min_length=10)


class CapabilityCase(BaseModel):
    """一个可独立复制、执行和确定性评分的 coding task。"""

    case_id: str = Field(pattern=r"^(?:[CH]\d{2}|HC\d{2})$")
    category: CaseCategory
    instruction: str = Field(min_length=20)
    workspace_fixture: str = "fixture"
    target_tests: list[str] = Field(min_length=1)
    regression_tests: list[str] = Field(min_length=1)
    hidden_tests: list[str] = Field(min_length=1)
    max_steps: int = Field(gt=0)
    timeout: int = Field(gt=0)
    # 可按 case 覆盖 provider 分层截止；缺省 None 保持既有 wall timeout 协议。
    provider_attempt_timeout_seconds: float | None = Field(default=None, gt=0)
    provider_stream_idle_timeout_seconds: float | None = Field(default=None, gt=0)
    difficulty: Literal["easy", "medium", "hard"] = "medium"
    tags: list[str] = Field(default_factory=list)
    protected_paths: list[str] = Field(default_factory=list)
    version: int = Field(default=1, gt=0)


class TestGroupResult(BaseModel):
    """一组 pytest 测试的确定性执行结果。"""

    passed: bool
    returncode: int | None = None
    stdout: str = ""
    stderr: str = ""
    infra_error: str | None = None


class GraderResult(BaseModel):
    """FAIL_TO_PASS、PASS_TO_PASS、hidden 与 workspace 四维评分。"""

    target: TestGroupResult
    regression: TestGroupResult
    hidden: TestGroupResult
    workspace_valid: bool
    workspace_message: str = ""
    workspace_violation_subtype: WorkspaceViolationSubtype | None = None


class PreflightResult(BaseModel):
    """正式 benchmark 前的 case/oracle/isolation 验证结论。"""

    case_id: str
    valid: bool
    baseline_target_fails: bool
    baseline_regression_passes: bool
    oracle_runs_passed: int
    oracle_runs_required: int
    workspace_isolation: bool
    hidden_isolation: bool
    nop_rejected: bool = False
    errors: list[str] = Field(default_factory=list)


class CapabilityTrialResult(BaseModel):
    """一次 capability trial 的执行事实、外部评分与安全诊断摘要。"""

    case_id: str
    trial_id: str
    classification: TrialClassification
    agent_status: str
    agent_reason: str | None = None
    failure_type: str | None = None
    grader: GraderResult | None = None
    metrics: dict[str, Any] = Field(default_factory=dict)
    final_message: str = ""
    artifact_dir: str
    patch_path: str | None = None
    trajectory_paths: list[str] = Field(default_factory=list)
    # 执行事实与评分事实分离；未知执行状态不能被解释成环境失败。
    execution_outcome: str = "UNKNOWN"
    root_cause: str = "UNKNOWN"
    execution_root_cause: str = "UNKNOWN"
    score_status: ScoreStatus = "SCORED"
    score_reason: str | None = None
    diagnostics_path: str | None = None


class AggregateResult(BaseModel):
    """一次 benchmark run 的能力指标、执行可靠性与失败计数。

    ``full_success_rate`` 保留 Phase 7A 兼容字段；Phase 7B-R2 另外明确
    ``execution_completion_rate`` 与 ``capability_success_rate`` 的分母，
    避免把能力成功误读成端到端执行可靠性。
    """

    trial_count: int
    launched_trials: int = 0
    scored_trials: int = 0
    not_scored_trials: int = 0
    execution_completion_rate: float = 0.0
    capability_success_rate: float = 0.0
    evaluable_trials: int
    full_success_rate: float
    fail_to_pass_rate: float
    pass_to_pass_rate: float
    hidden_pass_rate: float
    workspace_valid_rate: float
    agent_failures: int
    infra_aborts: int
    evaluation_limits: int = 0
    failure_taxonomy: dict[str, int] = Field(default_factory=dict)
