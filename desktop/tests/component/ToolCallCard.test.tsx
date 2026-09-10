import { describe, it, expect } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { ToolCallCard } from '@renderer/components/chat/ToolCallCard'
import type { ToolCall } from '@renderer/mocks/types'

const base: ToolCall = {
  id: 't1', name: 'Read', state: 'success',
  target: 'src/session/manager.py',
  args: { path: 'src/session/manager.py' },
  durationMs: 18,
  result: '142 lines'
}

describe('ToolCallCard', () => {
  it('默认折叠，不显示详情', () => {
    render(<ToolCallCard tool={base} />)
    expect(screen.getByTestId('tool-card')).toBeInTheDocument()
    expect(screen.queryByTestId('tool-detail')).toBeNull()
    expect(screen.getByTestId('tool-row')).toHaveAttribute('aria-expanded', 'false')
  })

  it('点击展开显示 Arguments / Target / Duration / Result', () => {
    render(<ToolCallCard tool={base} />)
    fireEvent.click(screen.getByTestId('tool-row'))

    const detail = screen.getByTestId('tool-detail')
    expect(detail).toHaveTextContent('Arguments')
    expect(detail).toHaveTextContent('path: src/session/manager.py')
    expect(detail).toHaveTextContent('Duration')
    expect(detail).toHaveTextContent('18ms')
    expect(detail).toHaveTextContent('142 lines')
    expect(screen.getByTestId('tool-row')).toHaveAttribute('aria-expanded', 'true')
  })

  it('再次点击收起', () => {
    render(<ToolCallCard tool={base} />)
    fireEvent.click(screen.getByTestId('tool-row'))
    fireEvent.click(screen.getByTestId('tool-row'))
    expect(screen.queryByTestId('tool-detail')).toBeNull()
  })

  it('failed 状态展开显示 Error', () => {
    render(
      <ToolCallCard
        tool={{ ...base, id: 't2', state: 'failed', error: 'FAILED tests/session/test_restore.py' }}
      />
    )
    expect(screen.getByTestId('tool-card')).toHaveAttribute('data-state', 'failed')
    fireEvent.click(screen.getByTestId('tool-row'))
    const detail = screen.getByTestId('tool-detail')
    expect(detail).toHaveTextContent('Error')
    expect(detail).toHaveTextContent('FAILED tests/session/test_restore.py')
  })

  it('running 状态不显示耗时', () => {
    render(<ToolCallCard tool={{ id: 't3', name: 'Write', state: 'running', target: 'a.py' }} />)
    expect(screen.getByTestId('tool-card')).toHaveAttribute('data-state', 'running')
    expect(screen.getByTestId('tool-row')).not.toHaveTextContent('ms')
  })

  it('长输出被截断', () => {
    render(<ToolCallCard tool={{ ...base, id: 't4', result: 'x'.repeat(1000) }} />)
    fireEvent.click(screen.getByTestId('tool-row'))
    const text = screen.getByTestId('tool-detail').textContent ?? ''
    expect(text).toContain('…')
    expect(text.length).toBeLessThan(500)
  })
})
