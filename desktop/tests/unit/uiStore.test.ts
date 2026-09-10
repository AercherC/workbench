import { describe, it, expect } from 'vitest'
import type { SessionSummary } from '@renderer/mocks/types'
import {
  createInitialUiState, toggleSidebar, handleEscape, setPopover,
  addContextChip, removeContextChip, nextMockChip,
  connectionLabel, connectionDotVar, isDisconnected, MOCK_CHIP_POOL,
  selectWorkspace, clearWorkspace, setAvailableModels, setCurrentModel,
  setRecentSessions, setHistoryState
} from '@renderer/stores/uiStore'
import { mockCurrentModel, mockAvailableModels, mockWorkspace } from '@renderer/mocks/mockData'

const fresh = () => createInitialUiState(mockCurrentModel)

describe('uiStore — 抽屉与浮层', () => {
  it('默认收起且无浮层', () => {
    const s = fresh()
    expect(s.sidebarOpen).toBe(false)
    expect(s.openPopover).toBe('none')
  })

  it('toggleSidebar 可开可关', () => {
    const s = toggleSidebar(fresh())
    expect(s.sidebarOpen).toBe(true)
    expect(toggleSidebar(s).sidebarOpen).toBe(false)
  })

  it('Esc 先关浮层再关抽屉', () => {
    let s = setPopover({ ...fresh(), sidebarOpen: true }, 'model')
    s = handleEscape(s)
    expect(s.openPopover).toBe('none')
    expect(s.sidebarOpen).toBe(true)
    s = handleEscape(s)
    expect(s.sidebarOpen).toBe(false)
  })

  it('Esc 不触碰连接状态、模型与 chip', () => {
    const s = { ...fresh(), sidebarOpen: true }
    const after = handleEscape(s)
    expect(after.connection).toBe(s.connection)
    expect(after.currentModel).toBe(s.currentModel)
    expect(after.contextChips).toBe(s.contextChips)
  })
})

describe('uiStore — Workspace（D4.4）', () => {
  it('默认无 workspace（回退 daemon 默认目录）', () => {
    expect(fresh().currentWorkspace).toBeNull()
  })

  it('selectWorkspace 设置当前并写入 Recent（去重、最多 8）', () => {
    let s = selectWorkspace(fresh(), mockWorkspace)
    expect(s.currentWorkspace).toBe(mockWorkspace)
    expect(s.recentWorkspaces).toHaveLength(1)
    // 再次选择同一 path 不重复
    s = selectWorkspace(s, mockWorkspace)
    expect(s.recentWorkspaces).toHaveLength(1)
  })

  it('clearWorkspace 回退默认目录', () => {
    const s = clearWorkspace(selectWorkspace(fresh(), mockWorkspace))
    expect(s.currentWorkspace).toBeNull()
  })
})

describe('uiStore — Models（D4.1）', () => {
  it('setAvailableModels 替换列表；setCurrentModel 改选', () => {
    let s = setAvailableModels(fresh(), mockAvailableModels)
    expect(s.availableModels).toBe(mockAvailableModels)
    const next = mockAvailableModels[1].id
    s = setCurrentModel(s, next)
    expect(s.currentModel).toBe(next)
  })
})

describe('uiStore — History（D4.2）', () => {
  it('setRecentSessions 有数据→loaded，空→empty', () => {
    const loaded = setRecentSessions(fresh(), makeRecent())
    expect(loaded.historyState).toBe('loaded')
    expect(loaded.recentSessions).toHaveLength(3)
    const empty = setRecentSessions(loaded, [])
    expect(empty.historyState).toBe('empty')
  })

  it('setHistoryState 直接改写加载状态', () => {
    expect(setHistoryState(fresh(), 'failed').historyState).toBe('failed')
  })
})

// 构造 SessionSummary[] 的小工具
function makeRecent(): SessionSummary[] {
  return [
    { session_id: 's1', title: 'T1', status: 'closed', updated_at: '2026-09-09T10:00:00Z' },
    { session_id: 's2', title: 'T2', status: 'closed', updated_at: '2026-09-08T18:30:00Z' },
    { session_id: 's3', title: 'T3', status: 'closed', updated_at: '2026-09-07T09:15:00Z' }
  ]
}

describe('uiStore — 连接状态', () => {
  it('文案与圆点颜色映射', () => {
    expect(connectionLabel('connected')).toBe('已连接')
    expect(connectionLabel('disconnected')).toBe('未连接')
    expect(connectionDotVar('error')).toBe('var(--danger)')
    expect(isDisconnected('disconnected')).toBe(true)
    expect(isDisconnected('connected')).toBe(false)
  })
})

describe('uiStore — Context chip', () => {
  it('可添加与移除', () => {
    let s = addContextChip(fresh(), { id: 'c1', label: 'loop.py' })
    expect(s.contextChips).toHaveLength(1)
    s = removeContextChip(s, 'c1')
    expect(s.contextChips).toHaveLength(0)
  })

  it('同 id 不重复添加', () => {
    let s = addContextChip(fresh(), { id: 'c1', label: 'loop.py' })
    s = addContextChip(s, { id: 'c1', label: 'loop.py' })
    expect(s.contextChips).toHaveLength(1)
  })

  it('nextMockChip 依次取未使用过的标签，取尽返回 null', () => {
    let s = fresh()
    let i = 0
    for (const expected of MOCK_CHIP_POOL) {
      const chip = nextMockChip(s, () => `c${i++}`)
      expect(chip?.label).toBe(expected)
      s = addContextChip(s, chip!)
    }
    expect(nextMockChip(s, () => 'x')).toBeNull()
  })
})
