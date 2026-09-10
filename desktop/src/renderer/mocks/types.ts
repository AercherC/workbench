// D2 统一类型定义 — 未来 D3 直接映射真实 daemon event

export type ConnectionState = 'disconnected' | 'connecting' | 'connected' | 'error'

export type RunState =
  | 'idle'
  | 'running'
  | 'awaiting_permission'
  | 'stopping'
  | 'success'
  | 'failed'

export type ToolState = 'running' | 'success' | 'failed'

export type SessionTabStatus = 'active' | 'inactive' | 'running' | 'unread' | 'failed'

export type PermissionState = 'pending' | 'allowed' | 'denied'

// Tab 定义 — D2（D4 新增 daemonSessionId / workspace 绑定真实 daemon 会话）
export interface SessionTab {
  id: string
  title: string
  status: SessionTabStatus
  isDraft: boolean
  /** 绑定的真实 daemon session_id；未创建时为 undefined（首次发送时 createSession） */
  daemonSessionId?: string
  /** 绑定的工作目录（可选，属于 Session，不修改 daemon 全局 cwd） */
  workspace?: WorkspaceRef
}

// 工作目录引用（D4.4 Workspace Picker）
export interface WorkspaceRef {
  path: string
  name: string
  git?: {
    branch?: string
    dirty?: boolean
  }
}

// 工具调用
export interface ToolCall {
  id: string
  name: string                 // Read / Bash / Write / ...
  state: ToolState
  target?: string              // 文件路径或命令
  args?: Record<string, string>
  startedAt?: number
  durationMs?: number
  result?: string
  error?: string
  expanded?: boolean
}

// 权限请求
export interface PermissionRequest {
  tool: string
  target: string
  reason: string
  /** daemon 侧 tool_use_id，用于回传 permission.respond（D3.7 闭环）。mock 场景可缺省。 */
  id?: string
}

// 聊天消息
export interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
}

/**
 * 有序时间线条目。
 *
 * D2 之前 UI 先渲染全部 user/assistant 消息再渲染 toolCalls，
 * 导致「已完成修改」排在工具卡片之前。改为单一有序 timeline 可保证
 * 渲染顺序与真实发生顺序一致，也让 D3 换成真实事件流时无需改结构。
 */
export type TimelineItem =
  | { kind: 'user'; id: string; content: string }
  | { kind: 'assistant'; id: string; content: string }
  | { kind: 'tool'; id: string; tool: ToolCall }

// 单个会话的完整运行时状态
export interface SessionState {
  id: string
  title: string
  isDraft: boolean
  runState: RunState
  timeline: TimelineItem[]
  permission?: PermissionRequest
  errorMessage?: string
}

// 上下文 chip
export interface ContextChipData {
  id: string
  label: string
}

// 模型
export interface ModelOption {
  id: string
  provider: string
  name: string
  /** 是否真实可用（配置了 provider / key）。首页只展示 available=true（D4.1） */
  available?: boolean
  /** 是否为默认模型 */
  isDefault?: boolean
}

// 真实可用模型（D4.1，来自统一配置层）
export interface AvailableModel {
  id: string
  label: string
  provider: string
  available: boolean
  isDefault: boolean
  /** 自定义 API Base（Desktop 侧新增的模型才有，本地网关 / Ollama 等） */
  apiBase?: string
  /** 是否已存有 API Key（永不回传明文，仅供 UI 显示「已配置」） */
  hasKey?: boolean
}

// Desktop 统一配置快照（由 main configService 输出）
export interface DesktopConfig {
  models: AvailableModel[]
  daemonHost: string
  daemonPort: number
  /** 上次使用的 workspace（可为 null → 回退默认目录） */
  lastWorkspace: WorkspaceRef | null
  recentWorkspaces: WorkspaceRef[]
}

// 历史会话摘要（与 daemon SessionSummary 对齐，供 Sidebar Recent 渲染）
export interface SessionSummary {
  session_id: string
  title: string
  status: string
  updated_at: string
}

// 历史加载状态（D4.2）
export type HistoryLoadState = 'loading' | 'loaded' | 'empty' | 'failed'

// Mock 演示场景
export type DemoScenario =
  | 'empty'
  | 'chat'
  | 'running'
  | 'permission'
  | 'completed'
  | 'failed'
  | 'disconnected'

// ---- 派生辅助 ----

export function messagesOf(session: SessionState): ChatMessage[] {
  return session.timeline
    .filter((i): i is Extract<TimelineItem, { kind: 'user' | 'assistant' }> =>
      i.kind === 'user' || i.kind === 'assistant')
    .map(i => ({ id: i.id, role: i.kind, content: i.content }))
}

export function toolCallsOf(session: SessionState): ToolCall[] {
  return session.timeline
    .filter((i): i is Extract<TimelineItem, { kind: 'tool' }> => i.kind === 'tool')
    .map(i => i.tool)
}
