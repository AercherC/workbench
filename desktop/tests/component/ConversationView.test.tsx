import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { ConversationView } from '@renderer/components/chat/ConversationView'
import type { SessionState, TimelineItem } from '@renderer/mocks/types'

function makeSession(n: number, overrides: Partial<SessionState> = {}): SessionState {
  const timeline: TimelineItem[] = Array.from({ length: n }, (_, i) => ({
    kind: 'user' as const,
    id: `u${i}`,
    content: `消息 ${i}`,
  }))
  return { id: 's1', title: 't', isDraft: false, runState: 'idle', timeline, ...overrides }
}

function renderView(session: SessionState) {
  render(
    <ConversationView
      session={session}
      onAllowPermission={vi.fn()}
      onDenyPermission={vi.fn()}
      onRetry={vi.fn()}
    />
  )
}

describe('ConversationView — 长历史增量渲染（D5）', () => {
  it('短历史全部渲染，不出现「显示更早」按钮', () => {
    renderView(makeSession(10))
    expect(screen.getByText('消息 0')).toBeInTheDocument()
    expect(screen.getByText('消息 9')).toBeInTheDocument()
    expect(screen.queryByTestId('conversation-more')).toBeNull()
  })

  it('长历史默认只渲染最近 40 条，避免一次性挂载上千节点', () => {
    renderView(makeSession(100))
    // 最新的可见
    expect(screen.getByText('消息 99')).toBeInTheDocument()
    // 最早的那批没被挂载
    expect(screen.queryByText('消息 0')).toBeNull()
    expect(screen.queryByText('消息 59')).toBeNull()
    expect(screen.getByTestId('conversation-more')).toHaveTextContent('显示更早的 40 条消息（共 60 条）')
  })

  it('点击「显示更早」再展开一批', () => {
    renderView(makeSession(100))
    fireEvent.click(screen.getByTestId('conversation-more'))
    expect(screen.getByText('消息 20')).toBeInTheDocument()
    expect(screen.queryByText('消息 19')).toBeNull()
  })

  it('失败态渲染错误提示', () => {
    renderView(makeSession(1, { runState: 'failed', errorMessage: '模型调用失败' }))
    expect(screen.getByText('模型调用失败')).toBeInTheDocument()
  })
})
