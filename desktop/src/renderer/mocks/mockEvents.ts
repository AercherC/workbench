/**
 * D2 MockEvent 层
 *
 * 这是 D2 与 D3 的接缝。UI 不认识「工具调用」「权限请求」这些概念的具体来源，
 * 只认识一批 typed event；runStore.applyEvent 负责把 event 折叠成 SessionState。
 *
 * D3 接入真实 daemon 时，只需写一个 adapter：
 *     IpcEvent -> MockEvent
 * 把 `scenarioScript()` 换成 socket 订阅即可，UI 与 store 不重写。
 *
 * 事件命名刻意贴近 daemon 侧语义（tool.call_started / run.finished 等），
 * 但不在 UI 文案中暴露。
 */
import type { PermissionRequest, ToolCall, ConnectionState } from './types'

export type MockEvent =
  /** 一次 run 开始：追加用户消息，进入 running */
  | { type: 'run.started'; content: string }
  /** 会话标题变更（首条用户消息确定标题） */
  | { type: 'session.renamed'; title: string }
  /** assistant 文本输出 */
  | { type: 'assistant.message'; content: string }
  /** assistant 流式增量 token（D3 真实 daemon 的 llm.token 映射而来）；追加到最后一条 assistant 消息 */
  | { type: 'assistant.token'; token: string }
  /** 工具开始执行 */
  | { type: 'tool.started'; tool: ToolCall }
  /** 工具执行成功 */
  | { type: 'tool.finished'; id: string; durationMs: number; result?: string }
  /** 工具执行失败 */
  | { type: 'tool.failed'; id: string; durationMs: number; error: string }
  /** 请求权限 */
  | { type: 'permission.requested'; request: PermissionRequest }
  /** 权限已裁决 */
  | { type: 'permission.resolved'; decision: 'allowed' | 'denied' }
  /** run 成功结束 */
  | { type: 'run.completed' }
  /** run 失败结束 */
  | { type: 'run.failed'; reason: string }
  /** run 被用户停止 */
  | { type: 'run.stopped' }
  /** run 重置为可再次提交 */
  | { type: 'run.reset' }
  /** 连接状态变化 */
  | { type: 'connection.changed'; state: ConnectionState }

export type MockEventType = MockEvent['type']

/** 带相对时间偏移的事件，供 demo 播放器按序投递 */
export interface TimedMockEvent {
  at: number          // 相对 run 起点的毫秒偏移
  event: MockEvent
}

const uid = (p: string) => `${p}-${Math.random().toString(36).slice(2, 10)}`

// ---- 工具样本工厂 ----

export function makeTool(
  name: string,
  target: string,
  args: Record<string, string>,
  extra: Partial<ToolCall> = {}
): ToolCall {
  return {
    id: extra.id ?? uid('tool'),
    name,
    state: extra.state ?? 'running',
    target,
    args: extra.args ?? args,
    ...extra
  }
}

export const readTool = (id = 't-read'): ToolCall => makeTool(
  'Read', 'src/session/manager.py', { path: 'src/session/manager.py' },
  { id, state: 'success', durationMs: 18 }
)

export const bashToolRunning = (id = 't-bash'): ToolCall => makeTool(
  'Bash', 'pytest tests/session -q', { command: 'pytest tests/session -q' },
  { id, state: 'running' }
)

export const bashToolSuccess = (id = 't-bash'): ToolCall => makeTool(
  'Bash', 'pytest tests/session -q', { command: 'pytest tests/session -q' },
  { id, state: 'success', durationMs: 2100, result: '5 passed in 0.42s' }
)

export const bashToolFailed = (id = 't-bash'): ToolCall => makeTool(
  'Bash', 'pytest tests/session -q', { command: 'pytest tests/session -q' },
  {
    id,
    state: 'failed',
    durationMs: 1800,
    error: 'FAILED tests/session/test_restore.py::test_recover_messages - assert 2 failed, 2 passed'
  }
)

export const writeToolSuccess = (id = 't-write'): ToolCall => makeTool(
  'Write', 'src/session/store.py', { path: 'src/session/store.py' },
  { id, state: 'success', durationMs: 320, result: 'file written (142 lines)' }
)

export const samplePermission: PermissionRequest = {
  tool: 'write_file',
  target: 'src/session/store.py',
  reason: '修改 Session 持久化逻辑'
}

// ---- 场景脚本 ----

/**
 * 主演示流程（D2 §13）：
 *   send → running → Read(success) → Bash(running→success)
 *        → permission.requested  ← 停在这里等用户裁决
 */
export function sendScript(userContent: string): TimedMockEvent[] {
  const title = userContent.slice(0, 20) || '新建会话'
  return [
    { at: 0, event: { type: 'run.started', content: userContent } },
    { at: 0, event: { type: 'session.renamed', title } },
    { at: 500, event: { type: 'assistant.message', content: '我先检查 SessionManager 和 SessionStore。' } },
    { at: 700, event: { type: 'tool.started', tool: readTool() } },
    { at: 900, event: { type: 'tool.finished', id: 't-read', durationMs: 18, result: '142 lines' } },
    { at: 1200, event: { type: 'tool.started', tool: bashToolRunning() } },
    { at: 2000, event: { type: 'tool.finished', id: 't-bash', durationMs: 2100, result: '5 passed in 0.42s' } },
    { at: 2400, event: { type: 'permission.requested', request: samplePermission } }
  ]
}

/** 用户点了「允许一次」后的续跑脚本 */
export function allowScript(): TimedMockEvent[] {
  return [
    { at: 0, event: { type: 'permission.resolved', decision: 'allowed' } },
    { at: 300, event: { type: 'tool.started', tool: makeTool('Write', 'src/session/store.py', { path: 'src/session/store.py' }, { id: 't-write' }) } },
    { at: 700, event: { type: 'tool.finished', id: 't-write', durationMs: 320, result: 'file written (142 lines)' } },
    { at: 1000, event: { type: 'assistant.message', content: '已完成修改，测试通过。' } },
    { at: 1000, event: { type: 'run.completed' } }
  ]
}

/** 用户点了「拒绝」后的续跑脚本 */
export function denyScript(): TimedMockEvent[] {
  return [
    { at: 0, event: { type: 'permission.resolved', decision: 'denied' } },
    { at: 0, event: { type: 'run.failed', reason: '权限被拒绝，任务未完成。' } }
  ]
}

/**
 * 失败流程（D2 集成测试第二条）：
 *   running → Bash failed → run failed
 */
export function failingScript(userContent: string): TimedMockEvent[] {
  const title = userContent.slice(0, 20) || '新建会话'
  return [
    { at: 0, event: { type: 'run.started', content: userContent } },
    { at: 0, event: { type: 'session.renamed', title } },
    { at: 300, event: { type: 'assistant.message', content: '我先跑一下现有测试。' } },
    { at: 600, event: { type: 'tool.started', tool: readTool() } },
    { at: 800, event: { type: 'tool.finished', id: 't-read', durationMs: 18, result: '142 lines' } },
    { at: 1100, event: { type: 'tool.started', tool: bashToolRunning() } },
    { at: 1900, event: { type: 'tool.failed', id: 't-bash', durationMs: 1800, error: bashToolFailed().error ?? '' } },
    { at: 2300, event: { type: 'run.failed', reason: '测试仍有 2 个失败。' } }
  ]
}

/** 演示用：按场景名取脚本（供测试与 dev 快捷键使用） */
export function scriptFor(scenario: 'send' | 'allow' | 'deny' | 'failing', content = ''): TimedMockEvent[] {
  switch (scenario) {
    case 'send': return sendScript(content)
    case 'allow': return allowScript()
    case 'deny': return denyScript()
    case 'failing': return failingScript(content)
  }
}
