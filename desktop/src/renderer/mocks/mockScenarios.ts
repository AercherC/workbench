// D2 Mock Scenarios — 8 个演示场景的初始 SessionState
// 设计目标：D3 时把 MockEvent 换成真实 IPC Event，UI 不重写
import type { DemoScenario, SessionState, ToolCall, ChatMessage } from './types'

const uid = () => Math.random().toString(36).slice(2, 10)

// ---- 工具调用样本 ----
export const toolRead: ToolCall = {
  id: 't-read',
  name: 'Read',
  state: 'success',
  target: 'src/session/manager.py',
  args: { path: 'src/session/manager.py' },
  durationMs: 18
}

export const toolBashSuccess: ToolCall = {
  id: 't-bash',
  name: 'Bash',
  state: 'success',
  target: 'pytest tests/session -q',
  args: { command: 'pytest tests/session -q' },
  durationMs: 2100,
  result: '5 passed in 0.42s'
}

export const toolBashFailed: ToolCall = {
  id: 't-bash-fail',
  name: 'Bash',
  state: 'failed',
  target: 'pytest tests/session -q',
  args: { command: 'pytest tests/session -q' },
  durationMs: 1800,
  error: 'FAILED tests/session/test_restore.py::test_recover_messages - assert 2 failed, 2 passed'
}

export const toolWriteRunning: ToolCall = {
  id: 't-write',
  name: 'Write',
  state: 'running',
  target: 'src/session/store.py'
}

export const toolWriteSuccess: ToolCall = {
  id: 't-write',
  name: 'Write',
  state: 'success',
  target: 'src/session/store.py',
  args: { path: 'src/session/store.py' },
  durationMs: 320,
  result: 'file written (142 lines)'
}

// ---- 消息样本 ----
const msgUser: ChatMessage = {
  id: uid(),
  role: 'user',
  content: '修复 Session 恢复后消息丢失的问题。'
}

const msgAssistantIntro: ChatMessage = {
  id: uid(),
  role: 'assistant',
  content: '我先检查 SessionManager 和 SessionStore。'
}

const msgAssistantDone: ChatMessage = {
  id: uid(),
  role: 'assistant',
  content: '已完成修改，测试通过。'
}

// ---- 各场景初始状态 ----
export function buildScenario(scenario: DemoScenario, tabId: string): SessionState {
  const base: SessionState = {
    id: tabId,
    title: '新建会话',
    isDraft: true,
    runState: 'idle',
    messages: [],
    toolCalls: []
  }

  switch (scenario) {
    case 'empty':
      return base

    case 'chat':
      return {
        ...base,
        isDraft: false,
        title: '修复 Session 恢复',
        runState: 'idle',
        messages: [msgUser, msgAssistantIntro]
      }

    case 'running':
      return {
        ...base,
        isDraft: false,
        title: '修复 Session 恢复',
        runState: 'running',
        messages: [
          msgUser,
          { id: uid(), role: 'assistant', content: '正在检查相关代码…' }
        ],
        toolCalls: [toolRead, { ...toolBashSuccess, state: 'running', id: 't-bash' }]
      }

    case 'permission':
      return {
        ...base,
        isDraft: false,
        title: '修复 Session 恢复',
        runState: 'awaiting_permission',
        messages: [
          msgUser,
          msgAssistantIntro
        ],
        toolCalls: [toolRead, toolBashSuccess],
        permission: {
          tool: 'write_file',
          target: 'src/session/store.py',
          reason: '修改 Session 持久化逻辑'
        }
      }

    case 'completed':
      return {
        ...base,
        isDraft: false,
        title: '修复 Session 恢复',
        runState: 'success',
        messages: [msgUser, msgAssistantIntro, msgAssistantDone],
        toolCalls: [toolRead, toolBashSuccess, toolWriteSuccess]
      }

    case 'failed':
      return {
        ...base,
        isDraft: false,
        title: '分析 Context 压缩',
        runState: 'failed',
        messages: [
          { id: uid(), role: 'user', content: '优化 Context 压缩策略' },
          { id: uid(), role: 'assistant', content: '我先跑一下现有测试。' }
        ],
        toolCalls: [toolRead, toolBashFailed],
        errorMessage: '测试仍有 2 个失败。'
      }

    case 'disconnected':
      return {
        ...base,
        runState: 'idle'
      }
  }
}

// 新建空会话状态
export function emptySession(tabId: string): SessionState {
  return buildScenario('empty', tabId)
}

// 失败场景会话
export function failedSession(tabId: string): SessionState {
  return buildScenario('failed', tabId)
}

