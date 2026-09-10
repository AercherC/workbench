import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, act } from '@testing-library/react'
import App from '@renderer/App'

const TASK = '修复 Session 恢复逻辑'

const advance = (ms: number) => act(() => { vi.advanceTimersByTime(ms) })

function submit(text: string) {
  const ta = screen.getByTestId('composer-input')
  fireEvent.change(ta, { target: { value: text } })
  fireEvent.keyDown(ta, { key: 'Enter' })
}

beforeEach(() => {
  vi.useFakeTimers()
  window.location.hash = ''
})

afterEach(() => {
  vi.useRealTimers()
})

describe('D2 集成流程 A — empty → send → running → permission → allowed → completed', () => {
  it('走完整条主流程', () => {
    render(<App />)

    // S1 Empty State：水印 + Composer + 发送禁用
    expect(screen.getByText('kamaclaude')).toBeInTheDocument()
    expect(screen.getByTestId('composer-input')).toBeInTheDocument()
    expect(screen.getByTestId('send-button')).toBeDisabled()

    // S2 Normal Chat：提交后用户消息与 assistant 开场出现
    submit(TASK)
    advance(600)
    const conversation = screen.getByTestId('conversation')
    expect(conversation).toHaveTextContent(TASK)
    expect(conversation).toHaveTextContent('我先检查 SessionManager 和 SessionStore。')

    // S3 Running：Send 变 Stop，Tab 显示 running
    expect(screen.getByTestId('stop-button')).toBeInTheDocument()
    expect(screen.queryByTestId('send-button')).toBeNull()
    expect(screen.getByTestId('tab')).toHaveAttribute('data-status', 'running')
    expect(screen.getByTestId('status-bar')).toHaveTextContent('运行中')

    // S4 Tool：Read 成功 + Bash 成功
    advance(1600)
    const cards = screen.getAllByTestId('tool-card')
    expect(cards.length).toBeGreaterThanOrEqual(2)
    expect(cards.every(c => c.getAttribute('data-state') === 'success')).toBe(true)

    // S5 Permission：出现权限卡，且只有两个按钮
    advance(400)
    const perm = screen.getByTestId('permission-card')
    expect(perm).toHaveTextContent('write_file')
    expect(screen.getByTestId('perm-allow')).toBeInTheDocument()
    expect(screen.getByTestId('perm-deny')).toBeInTheDocument()

    // 允许一次 → Write 成功
    fireEvent.click(screen.getByTestId('perm-allow'))
    advance(1200)

    // S6 Completed：最终消息在工具卡片之后，Composer 恢复 Send
    expect(screen.getByText('已完成修改，测试通过。')).toBeInTheDocument()
    expect(screen.getByTestId('send-button')).toBeInTheDocument()
    expect(screen.queryByTestId('stop-button')).toBeNull()
    expect(screen.getByTestId('tab')).toHaveAttribute('data-status', 'active')
    expect(screen.getAllByTestId('tool-card').every(c => c.getAttribute('data-state') === 'success')).toBe(true)
  })

  it('Esc 关闭抽屉但不裁决权限', () => {
    render(<App />)
    submit(TASK)
    advance(2500)
    expect(screen.getByTestId('permission-card')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('toggle-sidebar'))
    expect(screen.getByTestId('sidebar-drawer')).toHaveAttribute('aria-hidden', 'false')

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.getByTestId('sidebar-drawer')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.getByTestId('permission-card')).toBeInTheDocument()
  })

  it('拒绝权限后进入失败态并可重试', () => {
    render(<App />)
    submit(TASK)
    advance(2500)
    fireEvent.click(screen.getByTestId('perm-deny'))
    advance(50)

    expect(screen.getByTestId('tab')).toHaveAttribute('data-status', 'failed')
    expect(screen.getByText('任务未完成。')).toBeInTheDocument()
    expect(screen.getByText('权限被拒绝，任务未完成。')).toBeInTheDocument()
    expect(screen.getByText('重试')).toBeInTheDocument()
  })
})

describe('D2 集成流程 B — running → tool failed → run failed', () => {
  it('失败场景说清发生了什么并给出下一步', () => {
    render(<App />)

    // Dev 快捷键 Ctrl+6 直接加载 failed 场景
    fireEvent.keyDown(window, { key: '6', code: 'Digit6', ctrlKey: true })

    const failedCards = screen.getAllByTestId('tool-card')
      .filter(c => c.getAttribute('data-state') === 'failed')
    expect(failedCards.length).toBeGreaterThanOrEqual(1)

    expect(screen.getByText('任务未完成。')).toBeInTheDocument()
    expect(screen.getByText('测试仍有 2 个失败。')).toBeInTheDocument()
    expect(screen.getByText('重试')).toBeInTheDocument()
    expect(screen.getByTestId('tab')).toHaveAttribute('data-status', 'failed')
  })
})

describe('D2 集成流程 C — Daemon Disconnected', () => {
  it('断连时禁用 Composer 并提供启动 / 重试入口', () => {
    render(<App />)
    fireEvent.keyDown(window, { key: '7', code: 'Digit7', ctrlKey: true })

    expect(screen.getByTestId('status-bar')).toHaveAttribute('data-connection', 'disconnected')
    expect(screen.getByTestId('composer-input')).toBeDisabled()
    expect(screen.getByTestId('start-service')).toBeInTheDocument()
    expect(screen.getByTestId('retry-connection')).toBeInTheDocument()
    expect(screen.getByTestId('status-bar')).toHaveTextContent('未连接')
    expect(screen.getByTestId('status-bar').textContent).not.toContain('ECONNREFUSED')
  })
})

describe('D2 集成 — Tab 与 Context Chip', () => {
  it('Ctrl+N 新建 Tab，Ctrl+W 关闭当前 Tab', () => {
    render(<App />)
    expect(screen.getAllByTestId('tab')).toHaveLength(1)

    fireEvent.keyDown(window, { key: 'n', ctrlKey: true })
    expect(screen.getAllByTestId('tab')).toHaveLength(2)

    fireEvent.keyDown(window, { key: 'w', ctrlKey: true })
    expect(screen.getAllByTestId('tab')).toHaveLength(1)
  })

  it('Context chip 可添加与删除', () => {
    render(<App />)
    fireEvent.click(screen.getByTestId('add-chip'))
    expect(screen.getByText('loop.py')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '移除 loop.py' }))
    expect(screen.queryByText('loop.py')).toBeNull()
  })
})
