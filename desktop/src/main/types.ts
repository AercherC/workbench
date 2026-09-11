/**
 * daemon IPC 的 TS 契约，镜像 src/kama_claude/core/bus/{commands,events}.py。
 *
 * 运行时 daemon 发的是普通 JSON（KamaClient 直接 JSON.parse 后喂给 eventAdapter），
 * 这里的联合类型仅用于让 IPC / adapter 层获得类型安全；未列出的字段保持宽松。
 */

// ---- 事件（daemon → client）----

export interface CoreStartedEvent {
  type: 'core.started'
  listen_addr: string
  version: string
}
export interface RunStartedEvent {
  type: 'run.started'
  run_id: string
  goal: string
  ts: string
}
export interface RunFinishedEvent {
  type: 'run.finished'
  run_id: string
  status: string // 'success' | 'failed'
  reason?: string | null
  steps: number
  ts: string
}
export interface StepStartedEvent {
  type: 'step.started'
  run_id: string
  step: number
  ts: string
}
export interface StepFinishedEvent {
  type: 'step.finished'
  run_id: string
  step: number
  ts: string
}
export interface ToolCallStartedEvent {
  type: 'tool.call_started'
  run_id: string
  tool_use_id: string
  tool_name: string
  params: Record<string, unknown>
  ts: string
}
export interface ToolCallFinishedEvent {
  type: 'tool.call_finished'
  run_id: string
  tool_use_id: string
  tool_name: string
  elapsed_ms: number
  output?: string
  ts: string
}
export interface ToolCallFailedEvent {
  type: 'tool.call_failed'
  run_id: string
  tool_use_id: string
  tool_name: string
  error_class: string
  error_message: string
  elapsed_ms: number
  attempt?: number
  ts: string
}
export interface LlmTokenEvent {
  type: 'llm.token'
  run_id: string
  token: string
  ts: string
}
export interface LlmUsageEvent {
  type: 'llm.usage'
  run_id: string
  input_tokens: number
  output_tokens: number
  cache_read_input_tokens: number
  cache_creation_input_tokens: number
  context_pct?: number
  ts: string
}
export interface LlmModelSelectedEvent {
  type: 'llm.model_selected'
  run_id: string
  model: string
  strategy: string
  ts: string
}
export interface LogLineEvent {
  type: 'log.line'
  run_id: string
  level: string
  source: string
  message: string
  ts: string
}
export interface SessionCreatedEvent {
  type: 'session.created'
  session_id: string
  mode: string
  ts: string
}
export interface SessionMessageReceivedEvent {
  type: 'session.message_received'
  session_id: string
  content: string
  ts: string
}
export interface SessionWaitingForInputEvent {
  type: 'session.waiting_for_input'
  session_id: string
  last_run_id: string
  ts: string
}
export interface SessionResumedEvent {
  type: 'session.resumed'
  session_id: string
  ts: string
}
export interface SessionClosedEvent {
  type: 'session.closed'
  session_id: string
  ts: string
}
export interface ContextCompactedEvent {
  type: 'context.compacted'
  session_id: string
  run_id: string
  original_tokens: number
  summary_tokens: number
  ts: string
}
export interface PermissionRequestedEvent {
  type: 'permission.requested'
  run_id: string
  tool_use_id: string
  tool_name: string
  params: Record<string, unknown>
  param_preview: string
  session_id: string
  ts: string
}
export interface PermissionGrantedEvent {
  type: 'permission.granted'
  run_id: string
  tool_use_id: string
  decision: string // 'allow_once' | 'always_allow' | 'auto_allow'
  ts: string
}
export interface PermissionDeniedEvent {
  type: 'permission.denied'
  run_id: string
  tool_use_id: string
  decision: string // 'deny_once' | 'always_deny' | 'auto_deny'
  ts: string
}
export interface SubagentStartedEvent {
  type: 'subagent.started'
  run_id: string
  parent_run_id: string
  description: string
  ts: string
}
export interface SubagentFinishedEvent {
  type: 'subagent.finished'
  run_id: string
  parent_run_id: string
  status: string
  ts: string
}
export interface SkillInvokedEvent {
  type: 'skill.invoked'
  skill_name: string
  arguments: string
  run_id: string
  ts: string
}

/**
 * 活动状态层事件（镜像 src/kama_claude/core/events/activity.py）。
 *
 * 由 daemon 侧的 ActivityTranslator 把原始 tool/step 事件旁路翻译而来，
 * 表达的是「Agent 当前处于哪个阶段」，不是模型内部思维（不含 reasoning/thinking）。
 * 本阶段只做契约镜像，renderer 渲染留到下一阶段（TUI/Desktop 布局冻结）。
 */
export interface AgentActivityEvent {
  type: 'agent.activity'
  run_id: string
  /** 稳定活动状态：type/message 描述阶段，related_tool 承载触发的工具名。 */
  activity: {
    type: 'planning' | 'exploring' | 'executing' | 'verifying' | 'recovering'
    message: string
    /** active=进行中；idle=该 run 已结束（用于清空阶段指示器）。 */
    status: 'active' | 'idle'
    related_tool: string | null
    timestamp: string
  }
}

export interface AgentObserverEvent {
  type: 'agent.observer'
  run_id: string
  /**
   * 行为诊断载荷：warning 是诊断标识（含 recovery_success 这类正向信号），
   * severity 为严重度，metrics 承载该规则的量化指标（如 count / recovery_attempts）。
   */
  diagnostics: {
    warning: 'repeated_failure' | 'recovery_success' | 'possible_early_stop'
    severity: 'info' | 'low' | 'medium' | 'high'
    metrics: Record<string, unknown>
  }
}

export type DaemonEvent =
  | CoreStartedEvent
  | RunStartedEvent
  | RunFinishedEvent
  | StepStartedEvent
  | StepFinishedEvent
  | ToolCallStartedEvent
  | ToolCallFinishedEvent
  | ToolCallFailedEvent
  | LlmTokenEvent
  | LlmUsageEvent
  | LlmModelSelectedEvent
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
  | SkillInvokedEvent
  | AgentActivityEvent
  | AgentObserverEvent

// ---- 命令参数（client → daemon，供 D3.3 IPC handler 使用）----

export interface PingParams {
  client: string
}
export interface AgentRunParams {
  goal: string
}
export interface EventSubscribeParams {
  topics: string[]
  scope?: string
  replay_from_run?: string | null
}
export interface SessionCreateParams {
  mode?: string
  title?: string
}
export interface SessionResumeParams {
  session_id: string
}
export interface SessionSendMessageParams {
  session_id: string
  content: string
}
export interface SessionGetHistoryParams {
  session_id: string
}
export interface SessionCloseParams {
  session_id: string
}
export interface PermissionRespondParams {
  tool_use_id: string
  decision: string
}
export interface SessionCompactParams {
  session_id: string
  focus?: string
}

export interface SessionSummary {
  session_id: string
  title: string
  status: string
  updated_at: string
}
