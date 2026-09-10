/**
 * runStore — RunState 迁移的唯一权威
 *
 * 全部是纯函数，不依赖 React、不依赖 Electron，因此可以直接单测。
 * D3 接入真实 daemon 后，只要把 IpcEvent 转成 MockEvent 再喂给 applyEvent，
 * 这一层与 UI 都不需要改。
 */
import type { MockEvent } from '../mocks/mockEvents'
import type { RunState, SessionState, SessionTabStatus, TimelineItem, ToolCall } from '../mocks/types'

let seq = 0
const defaultId = (prefix = 'id') => `${prefix}-${Date.now().toString(36)}-${(seq++).toString(36)}`

/** 是否处于「不可再次提交」的运行中状态 */
export function isBusy(runState: RunState): boolean {
  return runState === 'running' || runState === 'awaiting_permission' || runState === 'stopping'
}

/** SessionState → Tab 状态点 */
export function tabStatusFor(session: SessionState): SessionTabStatus {
  if (session.runState === 'failed') return 'failed'
  if (isBusy(session.runState)) return 'running'
  return 'active'
}

/** 更新 timeline 中某个 tool */
function patchTool(
  session: SessionState,
  id: string,
  patch: (t: ToolCall) => ToolCall
): SessionState {
  return {
    ...session,
    timeline: session.timeline.map(item =>
      item.kind === 'tool' && item.id === id
        ? { ...item, tool: patch(item.tool) }
        : item
    )
  }
}

/** 追加一条 timeline 条目 */
function append(session: SessionState, item: TimelineItem): SessionState {
  return { ...session, timeline: [...session.timeline, item] }
}

/**
 * 把一个 MockEvent 折叠进 SessionState。
 * 未知事件原样返回，保证向前兼容（D3 新增事件不会让 UI 崩）。
 */
export function applyEvent(
  session: SessionState,
  event: MockEvent,
  mkId: () => string = defaultId
): SessionState {
  switch (event.type) {
    case 'run.started':
      return {
        ...append(session, { kind: 'user', id: mkId(), content: event.content }),
        isDraft: false,
        runState: 'running',
        permission: undefined,
        errorMessage: undefined
      }

    case 'session.renamed':
      return { ...session, title: event.title }

    case 'assistant.message':
      return append(session, { kind: 'assistant', id: mkId(), content: event.content })

    case 'assistant.token': {
      // 把增量 token 追加到最后一条 assistant 消息；若还没有则新建一条
      const timeline = session.timeline
      const last = timeline[timeline.length - 1]
      if (last && last.kind === 'assistant') {
        return {
          ...session,
          timeline: timeline.map((it, i) =>
            i === timeline.length - 1 && it.kind === 'assistant'
              ? { ...it, content: it.content + event.token }
              : it
          )
        }
      }
      return append(session, { kind: 'assistant', id: mkId(), content: event.token })
    }

    case 'tool.started':
      return append(session, {
        kind: 'tool',
        id: event.tool.id,
        tool: { ...event.tool, state: 'running' }
      })

    case 'tool.finished':
      return patchTool(session, event.id, t => ({
        ...t,
        state: 'success',
        durationMs: event.durationMs,
        result: event.result ?? t.result
      }))

    case 'tool.failed':
      return patchTool(session, event.id, t => ({
        ...t,
        state: 'failed',
        durationMs: event.durationMs,
        error: event.error
      }))

    case 'permission.requested':
      return { ...session, runState: 'awaiting_permission', permission: event.request }

    case 'permission.resolved':
      return event.decision === 'allowed'
        ? { ...session, permission: undefined, runState: 'running' }
        : {
            ...session,
            permission: undefined,
            runState: 'failed',
            errorMessage: '权限被拒绝，任务未完成。'
          }

    case 'run.completed':
      return { ...session, runState: 'success', permission: undefined }

    case 'run.failed':
      return { ...session, runState: 'failed', permission: undefined, errorMessage: event.reason }

    case 'run.stopped':
      return { ...session, runState: 'idle', permission: undefined }

    case 'run.reset':
      return { ...session, runState: 'idle', errorMessage: undefined, permission: undefined }

    // 连接状态不属于单个会话，由 uiStore 处理
    case 'connection.changed':
      return session
  }
}

/** 顺序折叠多个事件 */
export function applyEvents(
  session: SessionState,
  events: MockEvent[],
  mkId: () => string = defaultId
): SessionState {
  return events.reduce<SessionState>((s, e) => applyEvent(s, e, mkId), session)
}

export { defaultId as makeId }

