import { describe, it, expect } from 'vitest'
import {
  createInitialTabs, newSession, closeTab, selectTab,
  addSession, dispatchEvent,
  setTabWorkspace, resumeTab, resolveTargetTab, dispatchToTab, setTabSessionId
} from '@renderer/stores/sessionStore'
import { mockWorkspace } from '@renderer/mocks/mockData'
import type { TimelineItem } from '@renderer/mocks/types'
import { failedSession } from '@renderer/mocks/mockScenarios'

describe('sessionStore — Tab 操作', () => {
  it('createInitialTabs 建立一个空会话', () => {
    const s = createInitialTabs('tab-1')
    expect(s.tabs).toHaveLength(1)
    expect(s.activeTabId).toBe('tab-1')
    expect(s.sessions['tab-1'].isDraft).toBe(true)
  })

  it('newSession 追加 Tab 并激活，旧 Tab 转为 inactive', () => {
    let s = createInitialTabs('tab-1')
    s = newSession(s, 'tab-2')
    expect(s.tabs).toHaveLength(2)
    expect(s.activeTabId).toBe('tab-2')
    expect(s.tabs[0].status).toBe('inactive')
    expect(s.tabs[1].status).toBe('active')
    expect(s.sessions['tab-2']).toBeDefined()
  })

  it('selectTab 切换激活项并同步状态', () => {
    let s = createInitialTabs('tab-1')
    s = newSession(s, 'tab-2')
    s = selectTab(s, 'tab-1')
    expect(s.activeTabId).toBe('tab-1')
    expect(s.tabs[0].status).toBe('active')
    expect(s.tabs[1].status).toBe('inactive')
  })

  it('selectTab 保留其它 Tab 的 failed 标记', () => {
    let s = createInitialTabs('tab-1')
    s = addSession(s, failedSession('tab-failed'), 'failed')
    s = selectTab(s, 'tab-1')
    expect(s.tabs.find(t => t.id === 'tab-failed')?.status).toBe('failed')
  })

  it('closeTab 关掉非激活 Tab 不改变激活项', () => {
    let s = createInitialTabs('tab-1')
    s = newSession(s, 'tab-2')
    s = selectTab(s, 'tab-1')
    s = closeTab(s, 'tab-2')
    expect(s.tabs).toHaveLength(1)
    expect(s.activeTabId).toBe('tab-1')
    expect(s.sessions['tab-2']).toBeUndefined()
  })

  it('closeTab 关掉激活 Tab 会切到相邻 Tab', () => {
    let s = createInitialTabs('tab-1')
    s = newSession(s, 'tab-2')
    s = newSession(s, 'tab-3')
    expect(s.activeTabId).toBe('tab-3')
    s = closeTab(s, 'tab-3')
    expect(s.activeTabId).toBe('tab-2')
    expect(s.tabs.map(t => t.id)).toEqual(['tab-1', 'tab-2'])
  })

  it('关掉最后一个 Tab 自动补一个新的空会话', () => {
    let s = createInitialTabs('tab-1')
    s = closeTab(s, 'tab-1')
    expect(s.tabs).toHaveLength(1)
    expect(s.sessions[s.activeTabId].isDraft).toBe(true)
    expect(s.sessions[s.activeTabId].timeline).toHaveLength(0)
  })
})

describe('sessionStore — dispatchEvent', () => {
  it('把事件施加到当前 Tab 并同步标题与状态点', () => {
    const content = '修复 Session 恢复后消息丢失的问题。'
    let s = createInitialTabs('tab-1')
    s = dispatchEvent(s, { type: 'run.started', content })
    s = dispatchEvent(s, { type: 'session.renamed', title: content.slice(0, 20) })
    expect(s.sessions['tab-1'].runState).toBe('running')
    expect(s.tabs[0].title).toBe(content.slice(0, 20))
    expect(s.tabs[0].isDraft).toBe(false)
    expect(s.tabs[0].status).toBe('running')
  })

  it('目标 Tab 不存在时原样返回', () => {
    const s = createInitialTabs('tab-1')
    const broken = { ...s, activeTabId: 'missing' }
    expect(dispatchEvent(broken, { type: 'run.completed' })).toBe(broken)
  })

  it('失败事件会把 Tab 标成 failed', () => {
    let s = createInitialTabs('tab-1')
    s = dispatchEvent(s, { type: 'run.failed', reason: '测试仍有 2 个失败。' })
    expect(s.tabs[0].status).toBe('failed')
  })
})

describe('sessionStore — D4 Tab↔Workspace 绑定', () => {
  it('setTabWorkspace 写入 workspace 且不影响其它 Tab', () => {
    let s = createInitialTabs('tab-1')
    s = newSession(s, 'tab-2')
    s = setTabWorkspace(s, 'tab-2', mockWorkspace)
    expect(s.tabs.find(t => t.id === 'tab-2')?.workspace).toBe(mockWorkspace)
    expect(s.tabs.find(t => t.id === 'tab-1')?.workspace).toBeUndefined()
  })

  it('workspace 属于 Session，不修改 daemon 全局 cwd（仅局部字段）', () => {
    let s = createInitialTabs('tab-1')
    s = setTabWorkspace(s, 'tab-1', mockWorkspace)
    expect(s.tabs[0].workspace?.path).toBe(mockWorkspace.path)
  })
})

describe('sessionStore — resumeTab（D4.2 历史恢复）', () => {
  it('用 timeline 重建会话、绑定 daemonSessionId，并激活该 Tab', () => {
    let s = createInitialTabs('tab-1')
    const tl: TimelineItem[] = [{ kind: 'user', id: 'u1', content: '之前的问题' }]
    s = resumeTab(s, { id: 'resume-s1', sessionId: 'sess-1', title: '之前的问题', timeline: tl })
    expect(s.activeTabId).toBe('resume-s1')
    expect(s.tabs.find(t => t.id === 'resume-s1')?.daemonSessionId).toBe('sess-1')
    expect(s.tabs.find(t => t.id === 'resume-s1')?.isDraft).toBe(false)
    expect(s.sessions['resume-s1'].timeline).toBe(tl)
    // 其它 Tab 退为 inactive
    expect(s.tabs.find(t => t.id === 'tab-1')?.status).toBe('inactive')
  })

  // D5：点历史记录时如果当前还是空草稿，就原地复用，不再「凭空多出一个窗口」
  it('reuseEmptyDraft：当前是空草稿时原地复用，不新增 Tab', () => {
    let s = createInitialTabs('tab-1')
    const tl: TimelineItem[] = [{ kind: 'user', id: 'u1', content: '历史第一条' }]
    s = resumeTab(
      s,
      { id: 'resume-s1', sessionId: 'sess-1', title: '历史第一条', timeline: tl, reuseEmptyDraft: true },
    )
    expect(s.tabs).toHaveLength(1)
    expect(s.activeTabId).toBe('tab-1')
    expect(s.tabs[0].daemonSessionId).toBe('sess-1')
    expect(s.tabs[0].isDraft).toBe(false)
    expect(s.sessions['tab-1'].timeline).toBe(tl)
    expect(s.sessions['tab-1'].id).toBe('tab-1')
  })

  it('reuseEmptyDraft：当前草稿已有内容时仍新开 Tab（不覆盖用户正在进行的对话）', () => {
    let s = createInitialTabs('tab-1')
    s = dispatchEvent(s, { type: 'run.started', content: '正在进行的对话' })
    const tl: TimelineItem[] = [{ kind: 'user', id: 'u1', content: '历史第一条' }]
    s = resumeTab(
      s,
      { id: 'resume-s1', sessionId: 'sess-1', title: '历史第一条', timeline: tl, reuseEmptyDraft: true },
    )
    expect(s.tabs).toHaveLength(2)
    expect(s.activeTabId).toBe('resume-s1')
    expect(s.sessions['tab-1'].timeline).toHaveLength(1)
  })
})

describe('sessionStore — 事件按 session/run 路由（D4 多 Tab 隔离）', () => {
  it('dispatchToTab 把事件施加到指定 Tab，而非 active Tab', () => {
    let s = createInitialTabs('tab-1')
    s = newSession(s, 'tab-2') // active = tab-2
    const before = s.sessions['tab-1'].timeline.length
    s = dispatchToTab(s, 'tab-1', { type: 'run.started', content: '来自 tab-1 的事件' })
    expect(s.sessions['tab-1'].timeline.length).toBe(before + 1)
    // active tab 完全不受影响
    expect(s.sessions['tab-2'].timeline.length).toBe(0)
  })

  it('resolveTargetTab：优先 session_id，其次 run_id→tabId，兜底 active', () => {
    let s = createInitialTabs('tab-1')
    s = newSession(s, 'tab-2')
    s = setTabSessionId(s, 'tab-1', 'sess-A')
    const map = new Map<string, string>([['run-9', 'tab-2']])

    // 1) session_id 直接命中
    expect(resolveTargetTab(s, 'sess-A', null, map)).toBe('tab-1')
    // 2) run_id 经映射命中
    expect(resolveTargetTab(s, null, 'run-9', map)).toBe('tab-2')
    // 3) 无 meta → 兜底 active
    expect(resolveTargetTab(s, null, null, map)).toBe(s.activeTabId)
    // 4) 未知 session/run → 兜底 active（不串台）
    expect(resolveTargetTab(s, 'unknown', 'run-x', map)).toBe(s.activeTabId)
  })
})
