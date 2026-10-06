"""
Agent 运行事件模型。

职责：定义从服务启动到模型、工具、会话和子 Agent 状态变化的事件契约。
架构位置：位于通信契约与传输层，连接独立客户端进程和 Core 内部命令、事件处理器。
主要流程：运行组件构造强类型事件，经 EventBus 发布，再被日志、IPC 和 TUI 消费。
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Discriminator, Field


class CoreStartedEvent(BaseModel):
    """core 守护进程启动完成，广播监听地址与版本。"""

    type: Literal["core.started"] = "core.started"
    listen_addr: str  # e.g. "127.0.0.1:7437"
    version: str


class RunStartedEvent(BaseModel):
    """一次 agent run 开始，携带目标 goal。"""

    type: Literal["run.started"] = "run.started"
    run_id: str
    goal: str
    ts: str  # ISO 8601


class RunFinishedEvent(BaseModel):
    """一次 agent run 结束，记录最终状态、原因与全程 token 消耗汇总。"""

    type: Literal["run.finished"] = "run.finished"
    run_id: str
    status: str  # "success" | "failed"
    reason: str | None = None  # "exceeded_max_steps" | "cancelled" | "llm_error" | ...
    steps: int
    # 保留 provider 原始 token 分类；缓存 token 是否计入上下文或价格由 provider 契约决定。
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    ts: str


class StepStartedEvent(BaseModel):
    """单个 agent 步骤（一次工具调用前后）开始。"""

    type: Literal["step.started"] = "step.started"
    run_id: str
    step: int
    ts: str


class StepFinishedEvent(BaseModel):
    """单个 agent 步骤结束。"""

    type: Literal["step.finished"] = "step.finished"
    run_id: str
    step: int
    ts: str


class ToolCallStartedEvent(BaseModel):
    """一个工具开始执行，记录工具名与参数（供 TUI 展示）。"""

    type: Literal["tool.call_started"] = "tool.call_started"
    run_id: str
    tool_use_id: str
    tool_name: str
    params: dict[str, Any]
    ts: str


class ToolCallFinishedEvent(BaseModel):
    """一个工具执行成功结束，携带耗时、输出与已观测 workspace 变更。"""

    type: Literal["tool.call_finished"] = "tool.call_finished"
    run_id: str
    tool_use_id: str
    tool_name: str
    elapsed_ms: int
    output: str = ""  # tool result content, for TUI display
    # 进程型工具的真实退出码；非进程工具为 null。
    exit_code: int | None = Field(
        default=None,
        description="进程型工具的原生退出码；非进程工具为 null。",
    )
    workspace_changes: list[str] | None = Field(
        default=None,
        description=(
            "本次调用期间变化的工作区相对路径；null 表示无法观测。"
        ),
    )
    ts: str


class ToolCallFailedEvent(BaseModel):
    """一个工具执行失败，记录错误分类、信息、重试次数和部分 workspace 变更。"""

    type: Literal["tool.call_failed"] = "tool.call_failed"
    run_id: str
    tool_use_id: str
    tool_name: str
    # "runtime_error" | "timeout" | "schema_error" | "permission_denied" | "rate_limited"
    error_class: str
    error_message: str
    elapsed_ms: int
    attempt: int = 1  # 1=first attempt, 2=first retry, 3=second retry
    # explicit|policy|workspace_boundary|timeout|cancelled|interrupted
    permission_reason: str | None = None
    # 仅当失败来自进程型工具时提供真实退出码；异常、权限和校验失败为 null。
    exit_code: int | None = Field(
        default=None,
        description="进程型工具的原生退出码；无进程退出码时为 null。",
    )
    workspace_changes: list[str] | None = Field(
        default=None,
        description=(
            "失败前变化的工作区相对路径；null 表示无法观测。"
        ),
    )
    ts: str


class LlmTokenEvent(BaseModel):
    """LLM 输出流式到达的增量 token（用于 TUI 实时渲染）。"""

    type: Literal["llm.token"] = "llm.token"
    run_id: str
    token: str
    ts: str


class LlmUsageEvent(BaseModel):
    """一次 LLM 调用的 token 用量统计。"""

    type: Literal["llm.usage"] = "llm.usage"
    run_id: str
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int
    cache_creation_input_tokens: int
    context_pct: float = 0.0
    ts: str


class LogLineEvent(BaseModel):
    """core 内部日志行事件（DEBUG/INFO/WARNING/ERROR），供 TUI 展示。"""

    type: Literal["log.line"] = "log.line"
    run_id: str
    level: str  # "DEBUG" | "INFO" | "WARNING" | "ERROR"
    source: str
    message: str
    ts: str


class SessionCreatedEvent(BaseModel):
    """新会话创建完成。"""

    type: Literal["session.created"] = "session.created"
    session_id: str
    mode: str
    ts: str


class SessionMessageReceivedEvent(BaseModel):
    """收到用户新消息。"""

    type: Literal["session.message_received"] = "session.message_received"
    session_id: str
    content: str
    ts: str


class SessionWaitingForInputEvent(BaseModel):
    """当前 run 结束，等待用户下一次输入。"""

    type: Literal["session.waiting_for_input"] = "session.waiting_for_input"
    session_id: str
    last_run_id: str
    ts: str


class SessionResumedEvent(BaseModel):
    """会话被恢复，继续之前的对话。"""

    type: Literal["session.resumed"] = "session.resumed"
    session_id: str
    ts: str


class SessionClosedEvent(BaseModel):
    """会话已关闭。"""

    type: Literal["session.closed"] = "session.closed"
    session_id: str
    ts: str


class ContextCompactedEvent(BaseModel):
    """上下文化压缩已完成，记录压缩前后 token 数。"""

    type: Literal["context.compacted"] = "context.compacted"
    session_id: str
    run_id: str
    original_tokens: int
    summary_tokens: int
    ts: str


class PermissionRequestedEvent(BaseModel):
    """工具调用等待用户权限审批，广播参数预览。"""

    type: Literal["permission.requested"] = "permission.requested"
    run_id: str
    tool_use_id: str
    tool_name: str
    params: dict[str, Any]
    param_preview: str
    session_id: str
    cwd: str | None = None
    workspace_path: str | None = None
    ts: str


class PermissionGrantedEvent(BaseModel):
    """权限审批通过。"""

    type: Literal["permission.granted"] = "permission.granted"
    run_id: str
    tool_use_id: str
    # "allow_once" | "full_access"（完全访问模式直通）
    decision: str
    reason: str = "explicit"  # explicit|auto|recovered
    ts: str


class PermissionDeniedEvent(BaseModel):
    """权限审批被拒绝。"""

    type: Literal["permission.denied"] = "permission.denied"
    run_id: str
    tool_use_id: str
    # "deny_once" | "policy" | "unattended"
    decision: str
    reason: str = "explicit"  # explicit|policy|workspace_boundary|timeout|cancelled|interrupted
    ts: str


class SubagentStartedEvent(BaseModel):
    """子 agent 启动，关联父 run。"""

    type: Literal["subagent.started"] = "subagent.started"
    run_id: str          # 子 agent run_id
    parent_run_id: str
    description: str
    ts: str


class SubagentFinishedEvent(BaseModel):
    """子 agent 执行结束。"""

    type: Literal["subagent.finished"] = "subagent.finished"
    run_id: str
    parent_run_id: str
    status: str          # "success" | "failed"
    ts: str


class SkillInvokedEvent(BaseModel):
    """一次 skill 被调用。"""

    type: Literal["skill.invoked"] = "skill.invoked"
    skill_name: str
    arguments: str
    run_id: str
    ts: str


# 根据 type 字段决定事件类型的判别联合
Event = Annotated[
    CoreStartedEvent
    | RunStartedEvent
    | RunFinishedEvent
    | StepStartedEvent
    | StepFinishedEvent
    | ToolCallStartedEvent
    | ToolCallFinishedEvent
    | ToolCallFailedEvent
    | LlmTokenEvent
    | LlmUsageEvent
    | LogLineEvent
    | SessionCreatedEvent
    | SessionMessageReceivedEvent
    | SessionWaitingForInputEvent
    | SessionResumedEvent
    | SessionClosedEvent
    | ContextCompactedEvent
    | PermissionRequestedEvent
    | PermissionGrantedEvent
    | PermissionDeniedEvent
    | SubagentStartedEvent
    | SubagentFinishedEvent
    | SkillInvokedEvent,
    Discriminator("type"),
]
