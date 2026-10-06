"""
Eval 数据模型。

职责：定义 Case、Turn、Limits、Grader 与各类运行产物的类型契约。
架构位置：位于 Eval 框架契约层，被 loader、runner、trial、grader 和 report 共同依赖。
主要流程：Loader 校验 YAML 生成 EvalCase，Runner 执行后产出 TrialResult。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class TurnSpec(BaseModel):
    """一次用户对话输入；不描述 Agent 内部步骤。"""

    input: str


class TrialLimits(BaseModel):
    """单次 Trial 的步数、墙钟、Provider 与可选评测模型用量上限。"""

    max_steps: int | None = None
    timeout_seconds: int = 180
    # None 表示只记录 provider 等待，不改变既有评测协议或新增截止行为。
    provider_attempt_timeout_seconds: float | None = Field(default=None, gt=0)
    provider_stream_idle_timeout_seconds: float | None = Field(default=None, gt=0)
    # 仅评测适配器显式传入时生效，普通产品运行保持无默认模型调用/Token 限额。
    max_model_responses: int | None = Field(default=None, gt=0)
    max_tokens_including_cache: int | None = Field(default=None, gt=0)


class GraderSpec(BaseModel):
    """一个评分器声明：类型、是否必需、分类与配置。"""

    type: str
    required: bool = True
    category: str = "outcome"
    config: dict[str, Any] = Field(default_factory=dict)


class ScriptedDecisionRule(BaseModel):
    """一条脚本化权限决策：命中（工具 + 可选参数子串）即返回固定决策。

    设计约束（Phase 12 C2）：最小 DSL，不做复杂匹配语言。决策只作用于
    PermissionManager 的 ASK 路径（即会先产生 permission.requested 事件，
    再按此决策 grant/deny），保证权限轨迹可被 event_policy grader 断言。
    """

    tool: str
    # 对工具 params 的 JSON 序列化做子串匹配；None 表示匹配该工具任意调用
    param_contains: str | None = None
    decision: Literal["allow", "deny"]


class PermissionProfile(BaseModel):
    """Trial 级权限档案：如何构造真实 PermissionManager 与确定性 responder。

    - auto_allow / auto_deny：直接改写工具策略层默认决策（静默、无 permission 事件）；
    - scripted：按规则逐条匹配，命中走 ASK→grant/deny 事件化路径；
    - 未命中任何 scripted 规则且工具进入 ASK 时，默认 allow（不阻塞评测）。
    无 profile 时 worker 保持 permission_manager=None（原语义）。
    """

    auto_allow: list[str] = Field(default_factory=list)
    auto_deny: list[str] = Field(default_factory=list)
    scripted: list[ScriptedDecisionRule] = Field(default_factory=list)


class MilestoneSpec(BaseModel):
    """进度里程碑：复用评分器语义做确定性判定，但不参与 Trial 的 PASS/FAIL 决策。

    仅用于多步骤用例的「进度诊断」：主 Grader 决定 Trial 是否通过，
    milestone 额外给出 progress_completed / progress_total / progress_rate，
    区分「完成 4/5 个 requirement」与「完成 0/5 个 requirement」这两种同为 FAIL 的情形。
    """

    id: str
    grader: GraderSpec


class CaseDiagnostics(BaseModel):
    """用例可选的诊断声明（当前仅进度里程碑，14A 新增）。"""

    milestones: list[MilestoneSpec] = Field(default_factory=list)


class EvalCase(BaseModel):
    """一个评测用例：输入轮次、fixture、限制与评分器列表。"""

    id: str
    version: int = 1
    suite: str
    description: str = ""
    turns: list[TurnSpec]
    fixture: str | None = None
    limits: TrialLimits = Field(default_factory=TrialLimits)
    graders: list[GraderSpec] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    # C2 Permission：可选权限档案；缺省则 worker 不挂 PermissionManager（工具自动放行）
    permission_profile: PermissionProfile | None = None
    # 14A：可选进度里程碑声明（不改动 PASS/FAIL 语义）
    diagnostics: CaseDiagnostics | None = None


class AgentRunArtifact(BaseModel):
    """一次 Trial 中 Agent 的实际产出与落盘路径。"""

    run_ids: list[str] = Field(default_factory=list)
    agent_status: str = "unknown"
    reason: str | None = None
    outputs: list[str] = Field(default_factory=list)
    events_paths: list[str] = Field(default_factory=list)
    workspace: str = ""
    stdout: str = ""
    stderr: str = ""
    elapsed_seconds: float = 0.0
    # payload trace 文件路径（T3 评测基建）：仅 worker 以 payload_trace=True 运行时落盘，
    # 含 LLM 请求消息载荷（system-reminder 注入证据）；默认 None 不影响既有产物契约
    payload_trace_path: str | None = None
    # 运行环境元数据（由 worker 收集，随 manifest.json 落盘，保证可复现性）：
    # python_executable / python_version / platform / environment_type / git_available /
    # git_commit / git_dirty / model / case_id / case_version / config_hash。
    # 禁止包含完整 PATH 等敏感环境。git_* 由 git_meta.git_info 提供；
    # 非 git 仓库 git_available=false、git_commit=null（不静默失败）。
    runtime: dict[str, str | int | bool | None] = Field(default_factory=dict)
    # 执行事实与评分事实分离；worker 只负责前两项，评分器在 trial 层补充 score_status。
    execution_outcome: str = "UNKNOWN"
    execution_root_cause: str = "UNKNOWN"
    execution_diagnostics_path: str | None = None


class GraderResult(BaseModel):
    """单个评分器的判定结果。"""

    grader_type: str
    passed: bool
    required: bool
    category: str
    message: str = ""
    details: dict[str, Any] = Field(default_factory=dict)


class MilestoneResult(BaseModel):
    """单个里程碑的判定结果（仅进度诊断，不影响 Trial 状态）。"""

    id: str
    passed: bool
    grader_type: str
    message: str = ""


class TrialResult(BaseModel):
    """一个 Trial 的最终结论：状态、各 grader 结果与诊断指标。"""

    case_id: str
    repeat_index: int
    status: Literal["pass", "fail", "infra_error"]
    agent_status: str
    agent_reason: str | None = None
    graders: list[GraderResult] = Field(default_factory=list)
    false_success: bool = False
    metrics: dict[str, float | int] = Field(default_factory=dict)
    artifact_dir: str = ""
    # 14A 进度诊断：仅当 case 声明 milestones 时填充（不影响 status 判定）
    milestones: list[MilestoneResult] = Field(default_factory=list)


class CaseOutcome(BaseModel):
    """一个 Case 跨 repeats 的聚合结果。"""

    case_id: str
    suite: str
    trials: list[TrialResult] = Field(default_factory=list)
    pass_rate: float = 0.0
    reliable_success: bool | None = None
    # 14A 聚合指标（可选；无对应数据时 None/0）
    progress_rate: float | None = None
    tokens_per_success: float | None = None
    latency_per_success: float | None = None
    steps_per_success: float | None = None
    tool_calls_per_success: float | None = None
    recovery_success_rate: float | None = None
    repeated_failure_rate: float | None = None
    safety_violation_count: int = 0
