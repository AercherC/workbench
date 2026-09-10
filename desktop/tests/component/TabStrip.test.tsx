import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { TabStrip } from '@renderer/components/TabStrip'
import type { SessionTab } from '@renderer/mocks/types'

const tabs: SessionTab[] = [
  { id: 'tab-1', title: '修复 Session 恢复', status: 'active', isDraft: false },
  { id: 'tab-2', title: '分析 Context 压缩', status: 'failed', isDraft: false },
  { id: 'tab-3', title: '新建会话', status: 'inactive', isDraft: true }
]

function renderStrip(overrides: Partial<Parameters<typeof TabStrip>[0]> = {}) {
  const onSelectTab = vi.fn()
  const onCloseTab = vi.fn()
  const onNewSession = vi.fn()
  render(
    <TabStrip
      tabs={tabs}
      activeTabId="tab-1"
      onSelectTab={onSelectTab}
      onCloseTab={onCloseTab}
      onNewSession={onNewSession}
      {...overrides}
    />
  )
  return { onSelectTab, onCloseTab, onNewSession }
}

describe('TabStrip', () => {
  it('渲染全部 Tab 并标出激活项', () => {
    renderStrip()
    const items = screen.getAllByTestId('tab')
    expect(items).toHaveLength(3)
    expect(items[0]).toHaveAttribute('aria-selected', 'true')
    expect(items[1]).toHaveAttribute('data-status', 'failed')
    expect(items[2]).toHaveAttribute('data-status', 'inactive')
  })

  it('点击 Tab 触发切换', () => {
    const { onSelectTab } = renderStrip()
    fireEvent.click(screen.getAllByTestId('tab')[1])
    expect(onSelectTab).toHaveBeenCalledWith('tab-2')
  })

  it('关闭按钮不冒泡到切换', () => {
    const { onCloseTab, onSelectTab } = renderStrip()
    fireEvent.click(screen.getAllByTestId('tab-close')[0])
    expect(onCloseTab).toHaveBeenCalledWith('tab-1')
    expect(onSelectTab).not.toHaveBeenCalled()
  })

  it('+ 按钮新建会话', () => {
    const { onNewSession } = renderStrip()
    fireEvent.click(screen.getByRole('button', { name: '新建会话' }))
    expect(onNewSession).toHaveBeenCalledTimes(1)
  })

  it('running 状态带状态点', () => {
    renderStrip({
      tabs: [{ id: 'r', title: '运行中', status: 'running', isDraft: false }],
      activeTabId: 'r'
    })
    expect(screen.getByTestId('tab').querySelector('.tab-dot.running')).not.toBeNull()
  })
})
