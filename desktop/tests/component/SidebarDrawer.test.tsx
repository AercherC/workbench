import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { SidebarDrawer } from '@renderer/components/SidebarDrawer'
import type { SessionSummary, HistoryLoadState } from '@renderer/mocks/types'

const recent: SessionSummary[] = [
  { session_id: 's1', title: '修复 Session 恢复逻辑', status: 'closed', updated_at: '2026-09-09T10:00:00Z' },
  { session_id: 's2', title: '总结 README', status: 'closed', updated_at: '2026-09-08T18:30:00Z' },
]

function renderDrawer(open: boolean, historyState: HistoryLoadState = 'loaded') {
  const onClose = vi.fn()
  const onNewSession = vi.fn()
  const onResume = vi.fn()
  const onOpenSettings = vi.fn()
  const onLoadFailed = vi.fn()
  const onLoadDisconnected = vi.fn()
  render(
    <SidebarDrawer
      open={open}
      onClose={onClose}
      onNewSession={onNewSession}
      recentSessions={recent}
      historyState={historyState}
      onResume={onResume}
      onOpenSettings={onOpenSettings}
      onLoadFailed={onLoadFailed}
      onLoadDisconnected={onLoadDisconnected}
    />
  )
  return { onClose, onNewSession, onResume, onOpenSettings, onLoadFailed, onLoadDisconnected }
}

describe('SidebarDrawer', () => {
  it('收起时不展示遮罩，并标记 aria-hidden', () => {
    renderDrawer(false)
    expect(screen.queryByTestId('sidebar-overlay')).toBeNull()
    expect(screen.getByTestId('sidebar-drawer')).toHaveAttribute('aria-hidden', 'true')
  })

  it('展开时展示遮罩与菜单项（D4.3 起无 Search）', () => {
    renderDrawer(true)
    expect(screen.getByTestId('sidebar-overlay')).toBeInTheDocument()
    expect(screen.getByTestId('sidebar-drawer')).toHaveAttribute('aria-hidden', 'false')
    expect(screen.getByTestId('sidebar-new-session')).toBeInTheDocument()
    expect(screen.getByText('最近会话')).toBeInTheDocument()
    expect(screen.getByText('设置')).toBeInTheDocument()
    // D4.3：搜索历史功能已彻底移除
    expect(screen.queryByText('搜索')).toBeNull()
  })

  it('点击遮罩关闭', () => {
    const { onClose } = renderDrawer(true)
    fireEvent.click(screen.getByTestId('sidebar-overlay'))
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('新建会话触发回调并关闭抽屉', () => {
    const { onNewSession, onClose } = renderDrawer(true)
    fireEvent.click(screen.getByTestId('sidebar-new-session'))
    expect(onNewSession).toHaveBeenCalledTimes(1)
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('点击设置打开设置面板并关闭抽屉', () => {
    const { onOpenSettings, onClose } = renderDrawer(true)
    fireEvent.click(screen.getByTestId('sidebar-settings'))
    expect(onOpenSettings).toHaveBeenCalledTimes(1)
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('不挤压主工作区：抽屉为 overlay 定位', () => {
    renderDrawer(true)
    expect(screen.getByTestId('sidebar-overlay')).toHaveClass('sidebar-overlay')
  })

  describe('历史会话列表（D4.2）', () => {
    it('loaded 且有数据 → 渲染 recent-session 列表', () => {
      renderDrawer(true, 'loaded')
      const items = screen.getAllByTestId('recent-session')
      expect(items).toHaveLength(2)
      expect(items[0]).toHaveTextContent('修复 Session 恢复逻辑')
    })

    it('loading → 展示加载中', () => {
      renderDrawer(true, 'loading')
      expect(screen.getByTestId('recent-loading')).toBeInTheDocument()
      expect(screen.queryByTestId('recent-session')).toBeNull()
    })

    it('empty → 展示空提示', () => {
      renderDrawer(true, 'empty')
      expect(screen.getByTestId('recent-empty')).toBeInTheDocument()
    })

    it('failed → 展示失败提示', () => {
      renderDrawer(true, 'failed')
      expect(screen.getByTestId('recent-failed')).toBeInTheDocument()
    })

    it('点击某个历史会话 → onResume 收到 session_id 并关闭抽屉', () => {
      const { onResume, onClose } = renderDrawer(true, 'loaded')
      fireEvent.click(screen.getAllByTestId('recent-session')[0])
      expect(onResume).toHaveBeenCalledWith('s1')
      expect(onClose).toHaveBeenCalledTimes(1)
    })
  })
})
