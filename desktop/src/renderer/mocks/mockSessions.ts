// D2 Mock 会话样本 — 8 个演示场景对应的固定 SessionState
// 与 mockEvents.ts 的区别：这里是「状态快照」，那里是「事件流」。
// 快照用于 dev 快捷键 / 截图直接跳到某个状态；事件流用于真实播放。
import type { SessionState, TimelineItem, ToolCall } from './types'
import {
  readTool, bashToolSuccess, bashToolFailed, writeToolSuccess,
  bashToolRunning, samplePermission
} from './mockEvents'

const user = (id: string, content: string): TimelineItem => ({ kind: 'user', id, content })
const assistant = (id: string, content: string): TimelineItem => ({ kind: 'assistant', id, content })
const tool = (t: ToolCall): TimelineItem => ({ kind: 'tool', id: t.id, tool: t })

export const SESSION_USER_TEXT = '修复 Session 恢复后消息丢失的问题。'

// ---- S1 Empty ----
export const sessionEmpty: SessionState = {
  id: 'sess-empty',
  title: '新建会话',
  isDraft: true,
  runState: 'idle',
  timeline: []
}

// ---- S2 Chat ----
export const sessionChat: SessionState = {
  id: 'sess-chat',
  title: '修复 Session 恢复',
  isDraft: false,
  runState: 'idle',
  timeline: [
    user('m-u1', SESSION_USER_TEXT),
    assistant('m-a1', '我先检查 SessionManager 和 SessionStore。')
  ]
}

// ---- S3 Running ----
export const sessionRunning: SessionState = {
  id: 'sess-running',
  title: '修复 Session 恢复',
  isDraft: false,
  runState: 'running',
  timeline: [
    user('m-u1', SESSION_USER_TEXT),
    assistant('m-a1', '正在检查相关代码…'),
    tool(readTool('t-read')),
    tool(bashToolRunning('t-bash'))
  ]
}

// ---- S5 Permission ----
export const sessionPermission: SessionState = {
  id: 'sess-permission',
  title: '修复 Session 恢复',
  isDraft: false,
  runState: 'awaiting_permission',
  timeline: [
    user('m-u1', SESSION_USER_TEXT),
    assistant('m-a1', '我先检查 SessionManager 和 SessionStore。'),
    tool(readTool('t-read')),
    tool(bashToolSuccess('t-bash'))
  ],
  permission: samplePermission
}

// ---- S6 Completed ----
export const sessionCompleted: SessionState = {
  id: 'sess-completed',
  title: '修复 Session 恢复',
  isDraft: false,
  runState: 'success',
  timeline: [
    user('m-u1', SESSION_USER_TEXT),
    assistant('m-a1', '我先检查 SessionManager 和 SessionStore。'),
    tool(readTool('t-read')),
    tool(bashToolSuccess('t-bash')),
    tool(writeToolSuccess('t-write')),
    assistant('m-a2', '已完成修改，测试通过。')
  ]
}

// ---- S7 Failed ----
export const sessionFailed: SessionState = {
  id: 'sess-failed',
  title: '分析 Context 压缩',
  isDraft: false,
  runState: 'failed',
  timeline: [
    user('m-u1', '优化 Context 压缩策略'),
    assistant('m-a1', '我先跑一下现有测试。'),
    tool(readTool('t-read')),
    tool(bashToolFailed('t-bash'))
  ],
  errorMessage: '测试仍有 2 个失败。'
}

// ---- S8 Disconnected（会话本身无内容，靠 ConnectionState 表达） ----
export const sessionDisconnected: SessionState = {
  id: 'sess-disconnected',
  title: '新建会话',
  isDraft: true,
  runState: 'idle',
  timeline: []
}
