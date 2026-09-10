/**
 * sessionStore — Tab / 会话集合的纯函数操作
 *
 * 不引入 Redux / Zustand：D2 只需要「active session / tabs / run state」，
 * 纯函数 + App 里一层 useState 就够，且天然可单测。
 */
import { emptySession } from '../mocks/mockScenarios'
import { applyEvent, tabStatusFor } from './runStore'
import type { MockEvent } from '../mocks/mockEvents'
import type { SessionState, SessionTab, SessionTabStatus, WorkspaceRef, TimelineItem } from '../mocks/types'

export interface SessionCollectionState {
  tabs: SessionTab[]
  activeTabId: string
  sessions: Record<string, SessionState>
}

export function createInitialTabs(tabId: string, title = '新建会话'): SessionCollectionState {
  return {
    tabs: [{ id: tabId, title, status: 'active', isDraft: true }],
    activeTabId: tabId,
    sessions: { [tabId]: emptySession(tabId) }
  }
}

/** 其余 Tab 全部置为 inactive（保留 failed 标记） */
function deactivateAll(tabs: SessionTab[]): SessionTab[] {
  return tabs.map(t => ({ ...t, status: t.status === 'failed' ? 'failed' : 'inactive' }))
}

/** 新建会话 Tab 并激活 */
export function newSession(state: SessionCollectionState, id: string): SessionCollectionState {
  const tab: SessionTab = { id, title: '新建会话', status: 'active', isDraft: true }
  return {
    tabs: [...deactivateAll(state.tabs), tab],
    activeTabId: id,
    sessions: { ...state.sessions, [id]: emptySession(id) }
  }
}

/**
 * 关闭 Tab。
 * 关掉最后一个时自动补一个新的空会话（桌面端不应出现「什么都没有」的状态）。
 */
export function closeTab(state: SessionCollectionState, tabId: string): SessionCollectionState {
  const remaining = state.tabs.filter(t => t.id !== tabId)
  if (remaining.length === 0) {
    const id = `${tabId}-replacement`
    return createInitialTabs(id)
  }
  const sessions = { ...state.sessions }
  delete sessions[tabId]

  if (tabId !== state.activeTabId) {
    return { tabs: remaining, activeTabId: state.activeTabId, sessions }
  }
  // 关掉的是当前 Tab：切到相邻的一个
  const closedIndex = state.tabs.findIndex(t => t.id === tabId)
  const next = remaining[Math.min(closedIndex, remaining.length - 1)]
  return {
    tabs: remaining.map(t => ({ ...t, status: t.id === next.id ? statusOf(t, next.id) : t.status })),
    activeTabId: next.id,
    sessions
  }
}

function statusOf(tab: SessionTab, activeId: string): SessionTabStatus {
  if (tab.status === 'failed') return 'failed'
  return tab.id === activeId ? 'active' : 'inactive'
}

/** 切换当前 Tab */
export function selectTab(state: SessionCollectionState, tabId: string): SessionCollectionState {
  return {
    ...state,
    activeTabId: tabId,
    tabs: state.tabs.map(t => ({ ...t, status: statusOf(t, tabId) }))
  }
}

/** 替换某个会话（applyEvent 之后调用） */
export function updateSession(
  state: SessionCollectionState,
  tabId: string,
  session: SessionState
): SessionCollectionState {
  const next = { ...state.sessions, [tabId]: session }
  return {
    ...state,
    sessions: next,
    tabs: state.tabs.map(t => t.id === tabId
      ? { ...t, title: session.title, isDraft: session.isDraft }
      : t)
  }
}

/** 整体替换当前 Tab 的会话（场景跳转用），并同步 Tab 状态点 */
export function replaceActiveSession(
  state: SessionCollectionState,
  session: SessionState,
  status: SessionTabStatus
): SessionCollectionState {
  return {
    ...state,
    sessions: { ...state.sessions, [state.activeTabId]: session },
    tabs: state.tabs.map(t => t.id === state.activeTabId
      ? { ...t, title: session.title, isDraft: session.isDraft, status }
      : t)
  }
}

/** 追加一个会话（侧边栏「加载失败场景」等演示入口） */
export function addSession(
  state: SessionCollectionState,
  session: SessionState,
  status: SessionTabStatus
): SessionCollectionState {
  const tab: SessionTab = {
    id: session.id,
    title: session.title,
    status,
    isDraft: session.isDraft
  }
  return {
    tabs: [...deactivateAll(state.tabs), tab],
    activeTabId: session.id,
    sessions: { ...state.sessions, [session.id]: session }
  }
}

/**
 * 把一个 MockEvent 施加到「指定 Tab」的会话上，并同步 Tab 标题与状态点。
 * D4 多 Tab 路由：事件携带 session_id / run_id，由调用方解析出目标 tabId 后传入。
 */
export function dispatchToTab(
  state: SessionCollectionState,
  tabId: string,
  event: MockEvent
): SessionCollectionState {
  const current = state.sessions[tabId]
  if (!current) return state

  const next = applyEvent(current, event)
  const status = tabStatusFor(next)

  return {
    ...state,
    sessions: { ...state.sessions, [tabId]: next },
    tabs: state.tabs.map(t =>
      t.id === tabId
        ? { ...t, title: next.title, isDraft: next.isDraft, status }
        : t
    )
  }
}

/**
 * 把一个 MockEvent 施加到「当前 Tab」的会话上（D3 的向后兼容入口）。
 */
export function dispatchEvent(
  state: SessionCollectionState,
  event: MockEvent
): SessionCollectionState {
  return dispatchToTab(state, state.activeTabId, event)
}

/** 把某个 Tab 绑定到真实 daemon session_id（D4 首次发送时调用）。 */
export function setTabSessionId(
  state: SessionCollectionState,
  tabId: string,
  sessionId: string
): SessionCollectionState {
  return {
    ...state,
    tabs: state.tabs.map(t => t.id === tabId ? { ...t, daemonSessionId: sessionId } : t)
  }
}

export function activeSession(state: SessionCollectionState): SessionState | undefined {
  return state.sessions[state.activeTabId]
}

/** 把某个 Tab 绑定到 workspace（D4.5，属于 Session，不修改 daemon 全局 cwd） */
export function setTabWorkspace(
  state: SessionCollectionState,
  tabId: string,
  workspace: WorkspaceRef,
): SessionCollectionState {
  return {
    ...state,
    tabs: state.tabs.map(t => t.id === tabId ? { ...t, workspace } : t),
  }
}

/**
 * 从 daemon 历史恢复出一个 Tab（D4.2）：绑定真实 session_id，
 * 用 historyToTimeline 重建的 timeline 填充会话，并设为 active。
 *
 * reuseEmptyDraft=true 时（D5）：如果当前激活的 Tab 还是一个「空草稿」，
 * 就直接把它原地变成历史会话，不再新开一个 Tab——用户点历史记录时
 * 不应该看到「又冒出一个窗口」。
 */
export function resumeTab(
  state: SessionCollectionState,
  opts: {
    id: string
    sessionId: string
    title: string
    timeline: TimelineItem[]
    workspace?: WorkspaceRef
    reuseEmptyDraft?: boolean
  },
): SessionCollectionState {
  const session: SessionState = {
    id: opts.id,
    title: opts.title || '未命名会话',
    isDraft: false,
    runState: 'idle',
    timeline: opts.timeline,
  }
  const active = state.sessions[state.activeTabId]
  const canReuse = Boolean(opts.reuseEmptyDraft)
    && Boolean(active) && active.isDraft && active.timeline.length === 0

  if (canReuse) {
    const tabId = state.activeTabId
    return {
      ...state,
      tabs: deactivateAll(state.tabs).map(t => t.id === tabId
        ? {
            ...t,
            title: session.title,
            isDraft: false,
            status: 'active' as SessionTabStatus,
            daemonSessionId: opts.sessionId,
            workspace: opts.workspace,
          }
        : t),
      activeTabId: tabId,
      sessions: { ...state.sessions, [tabId]: { ...session, id: tabId } },
    }
  }

  const tab: SessionTab = {
    id: opts.id,
    title: session.title,
    status: 'active',
    isDraft: false,
    daemonSessionId: opts.sessionId,
    workspace: opts.workspace,
  }
  return {
    tabs: [...deactivateAll(state.tabs), tab],
    activeTabId: opts.id,
    sessions: { ...state.sessions, [opts.id]: session },
  }
}

/**
 * 根据事件携带的 session_id / run_id 解析目标 Tab（D4 多 Tab 路由）。
 * 优先用 session_id 直接命中；其次用 run_id→tabId 映射；兜底回退 activeTabId。
 */
export function resolveTargetTab(
  state: SessionCollectionState,
  sessionId: string | null,
  runId: string | null,
  runToTab: Map<string, string>
): string {
  if (sessionId) {
    const hit = state.tabs.find(t => t.daemonSessionId === sessionId)
    if (hit) return hit.id
  }
  if (runId) {
    const hit = runToTab.get(runId)
    if (hit && state.sessions[hit]) return hit
  }
  return state.activeTabId
}
