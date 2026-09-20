"""
IPC 命令与响应模型。

职责：定义客户端请求和 Core 返回值的 Pydantic 契约。
架构位置：位于通信契约与传输层，连接独立客户端进程和 Core 内部命令、事件处理器。
主要流程：各命令模型校验输入，处理器执行后构造对应 Result，再由信封层序列化。
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Discriminator

from kama_claude.core.permissions.policy import PermissionInteraction, PermissionMode
from kama_claude.core.session.model import SessionMode, SessionStatus


class PingCommand(BaseModel):
    """心跳探测命令：客户端向 core 守护进程发起存活检查。"""

    type: Literal["core.ping"] = "core.ping"
    client: str


class PongResult(BaseModel):
    """core.ping 的响应：返回服务版本、运行时长与接收时间，用于验证 IPC 链路可用。"""

    server_version: str
    uptime_ms: int
    received_at: str  # ISO 8601


class AgentRunCommand(BaseModel):
    """发起一次 agent 任务，并原子携带 workspace 与权限 profile。"""

    type: Literal["agent.run"] = "agent.run"
    goal: str
    workspace_path: str | None = None
    # 未传 profile 的历史调用保持 Product 默认 ASK + INTERACTIVE。
    permission_mode: PermissionMode = PermissionMode.ASK
    permission_interaction: PermissionInteraction = PermissionInteraction.INTERACTIVE


class AgentRunResult(BaseModel):
    """agent.run 的响应，只携带 run_id，供客户端后续跟踪该任务。"""

    run_id: str


class EventSubscribeCommand(BaseModel):
    """订阅事件流：客户端按 topic 模式接收 core 推送的事件，可选先回放历史。"""

    type: Literal["event.subscribe"] = "event.subscribe"
    topics: list[str]          # fnmatch 模式，如 ["step.*", "tool.*"]
    scope: str = "global"      # "global" | "run:<run_id>"
    replay_from_run: str | None = None  # 设置则先从 events.jsonl 回放历史再接实时流


class EventSubscribeResult(BaseModel):
    """event.subscribe 的响应：返回订阅 ID 与回放的历史条数。"""

    subscription_id: str
    replayed_count: int = 0


class SessionCreateCommand(BaseModel):
    """创建新会话：mode 决定是交互式 chat 还是单次 one_shot。

    workspace_path 为可选字段，将绑定到该会话（属于 Session，而非全局 cwd）。
    多项目并行时由 Desktop 逐会话传递，daemon 不会因此修改自身全局工作目录。
    """

    type: Literal["session.create"] = "session.create"
    mode: SessionMode = "chat"
    title: str = ""
    workspace_path: str | None = None


class SessionCreateResult(BaseModel):
    """session.create 的响应：返回新会话 ID 与其当前状态。"""

    session_id: str
    status: SessionStatus


class SessionSummary(BaseModel):
    """历史会话列表项：只携带选择界面需要的摘要字段。"""

    session_id: str
    title: str
    status: SessionStatus
    updated_at: str


class SessionListCommand(BaseModel):
    """列出磁盘中可恢复的聊天会话。"""

    type: Literal["session.list"] = "session.list"


class SessionListResult(BaseModel):
    """session.list 响应：按最近更新时间倒序返回会话摘要。"""

    sessions: list[SessionSummary]


class SessionResumeCommand(BaseModel):
    """恢复指定历史会话并重新装入 daemon 内存。"""

    type: Literal["session.resume"] = "session.resume"
    session_id: str


class SessionResumeResult(BaseModel):
    """session.resume 响应：返回恢复后的会话 ID 和状态。"""

    session_id: str
    status: SessionStatus


class SessionSendMessageCommand(BaseModel):
    """向指定会话发送一条用户消息，触发对应的一次 agent run。"""

    type: Literal["session.send_message"] = "session.send_message"
    session_id: str
    content: str


class SessionSendMessageResult(BaseModel):
    """session.send_message 的响应：返回本次消息触发的 run_id。"""

    run_id: str


class SessionGetHistoryCommand(BaseModel):
    """查询指定会话的完整消息历史。"""

    type: Literal["session.get_history"] = "session.get_history"
    session_id: str


class SessionGetHistoryResult(BaseModel):
    """session.get_history 的响应：以 Anthropic messages 格式返回历史消息。"""

    messages: list[dict[str, Any]]


class SessionCloseCommand(BaseModel):
    """关闭指定会话，结束其关联的 run 与资源。"""

    type: Literal["session.close"] = "session.close"
    session_id: str


class SessionCloseResult(BaseModel):
    """session.close 的响应：返回会话关闭后的最终状态。"""

    status: SessionStatus


class CheckpointEntry(BaseModel):
    """一个 kama: checkpoint commit 的展示条目。"""

    sha: str
    short: str
    message: str


class WorkspaceCheckpointsCommand(BaseModel):
    """列出会话绑定工作区内的 kama checkpoint（D3 /rewind 的数据面）。"""

    type: Literal["workspace.checkpoints"] = "workspace.checkpoints"
    session_id: str
    limit: int = 20


class WorkspaceCheckpointsResult(BaseModel):
    """workspace.checkpoints 的响应：检查点列表（最新在前）。"""

    workspace: str
    checkpoints: list[CheckpointEntry]


class WorkspaceRewindCommand(BaseModel):
    """把会话绑定工作区回退到指定 checkpoint（reset --hard，仅文件产物）。"""

    type: Literal["workspace.rewind"] = "workspace.rewind"
    session_id: str
    sha: str


class WorkspaceRewindResult(BaseModel):
    """workspace.rewind 的响应：rewound=false 时 error 携带原因。"""

    rewound: bool
    short: str = ""
    message: str = ""
    error: str = ""


class PermissionRespondCommand(BaseModel):
    """客户端上报工具调用的权限审批决策，core 据此放行或拒绝对应工具。"""

    type: Literal["permission.respond"] = "permission.respond"
    tool_use_id: str
    # 只允许对当前工具调用做一次性裁决。
    decision: str


class PermissionRespondResult(BaseModel):
    """permission.respond 的响应：区分已接受、重复、过期和未知回复。"""

    ok: bool = True
    status: str = "accepted"  # accepted|duplicate|expired|unknown|invalid
    message: str = "permission response accepted"
    decision: str = ""


class PermissionModeGetCommand(BaseModel):
    """读取指定 session 的当前权限模式，不依赖普通 Agent 消息。"""

    type: Literal["permission.mode.get"] = "permission.mode.get"
    session_id: str


class PermissionModeGetResult(BaseModel):
    """permission.mode.get 的响应：返回 session 当前模式。"""

    session_id: str
    mode: PermissionMode


class PermissionModeSetCommand(BaseModel):
    """设置指定 session 的权限模式，只影响后续工具调用。"""

    type: Literal["permission.mode.set"] = "permission.mode.set"
    session_id: str
    mode: PermissionMode


class PermissionModeSetResult(BaseModel):
    """permission.mode.set 的响应：返回实际生效的 session 模式。"""

    session_id: str
    mode: PermissionMode


class PendingPermission(BaseModel):
    """TUI 重连时恢复的待审批请求快照，不包含进程内 Future。"""

    tool_use_id: str
    run_id: str
    session_id: str
    tool_name: str
    params: dict[str, Any]
    param_preview: str
    created_at: str
    expires_at: str | None = None
    status: str = "pending"
    decision: str = ""
    reason: str = ""


class PermissionPendingCommand(BaseModel):
    """查询当前 Core 中仍等待用户处理的权限请求。"""

    type: Literal["permission.pending"] = "permission.pending"
    session_id: str = ""


class PermissionPendingResult(BaseModel):
    """permission.pending 响应：按创建时间返回同一批 pending 请求。"""

    pending: list[PendingPermission]


class PermissionListCommand(BaseModel):
    """permission.list 是 permission.pending 的兼容别名。"""

    type: Literal["permission.list"] = "permission.list"
    session_id: str = ""


class SessionCompactCommand(BaseModel):
    """手动压缩会话上下文：将历史摘要化以释放 token 预算。"""

    type: Literal["session.compact"] = "session.compact"
    session_id: str
    focus: str = ""


class SessionCompactResult(BaseModel):
    """session.compact 的响应：返回压缩前后的 token 用量统计。"""

    summary_tokens: int
    saved_tokens: int


class ConfigGetCommand(BaseModel):
    """读取 daemon 生效的运行配置摘要（不含任何密钥明文）。"""

    type: Literal["config.get"] = "config.get"


class ConfigGetResult(BaseModel):
    """config.get 响应：前端据此推断真实可用模型，绝不回传密钥明文。"""

    default_model: str
    provider: str
    api_key_present: bool
    host: str
    port: int


# 根据 type 字段决定命令类型的判别联合
Command = Annotated[
    PingCommand
    | AgentRunCommand
    | EventSubscribeCommand
    | SessionCreateCommand
    | SessionListCommand
    | SessionResumeCommand
    | SessionSendMessageCommand
    | SessionGetHistoryCommand
    | SessionCloseCommand
    | WorkspaceCheckpointsCommand
    | WorkspaceRewindCommand
    | PermissionRespondCommand
    | PermissionModeGetCommand
    | PermissionModeSetCommand
    | PermissionPendingCommand
    | PermissionListCommand
    | SessionCompactCommand
    | ConfigGetCommand,
    Discriminator("type"),
]
