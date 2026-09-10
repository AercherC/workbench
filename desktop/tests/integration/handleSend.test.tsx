import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react'
import App from '@renderer/App'
import { mockWorkspace } from '@renderer/mocks/mockData'

type DaemonEventPayload = { event: unknown; session_id: string | null; run_id: string | null }

function makeFakeDaemon() {
  const handlers: ((p: DaemonEventPayload) => void)[] = []
  const api = {
    start: vi.fn().mockResolvedValue('ready'),
    ping: vi.fn().mockResolvedValue({ ok: true }),
    run: vi.fn(),
    subscribe: vi.fn(),
    createSession: vi.fn().mockResolvedValue({ session_id: 'sess-x', status: 'ok' }),
    listSessions: vi.fn().mockResolvedValue({ sessions: [] }),
    resumeSession: vi.fn().mockResolvedValue({ session_id: 'sess-x', status: 'ok' }),
    sendMessage: vi.fn().mockResolvedValue({ run_id: 'run-x' }),
    getHistory: vi.fn().mockResolvedValue({ messages: [] }),
    closeSession: vi.fn().mockResolvedValue({ status: 'ok' }),
    respondPermission: vi.fn().mockResolvedValue({ ok: true }),
    compactSession: vi.fn().mockResolvedValue({ summary_tokens: 1, saved_tokens: 1 }),
    getConfig: vi.fn(),
    onEvent: vi.fn((cb: (p: DaemonEventPayload) => void) => {
      handlers.push(cb)
      return () => {}
    }),
  }
  return { api, handlers }
}

function submit(text: string) {
  const ta = screen.getByTestId('composer-input') as HTMLTextAreaElement
  fireEvent.change(ta, { target: { value: text } })
  fireEvent.keyDown(ta, { key: 'Enter' })
}

let fake: ReturnType<typeof makeFakeDaemon>

beforeEach(() => {
  fake = makeFakeDaemon()
  ;(window as Window).daemonApi = fake.api as unknown as Window['daemonApi']
})

afterEach(() => {
  // @ts-expect-error 清理，避免泄漏到其它测试文件
  window.daemonApi = undefined
})

describe('D4 集成 — handleSend 走真实 session（fake daemon）', () => {
  it('首次发送 createSession（绑定 workspace）→ 之后 sendMessage 复用同一 thread', async () => {
    render(<App />)

    submit('修复 Session 恢复逻辑')
    await waitFor(() => expect(fake.api.createSession).toHaveBeenCalled())
    expect(fake.api.createSession).toHaveBeenCalledWith('chat', '修复 Session 恢复逻辑'.slice(0, 20), mockWorkspace.path)

    await waitFor(() => expect(fake.api.sendMessage).toHaveBeenCalledTimes(1))
    expect(fake.api.sendMessage).toHaveBeenCalledWith('sess-x', '修复 Session 恢复逻辑')

    // 第二次发送：不应再 createSession，直接 sendMessage 复用 thread
    submit('继续：加一个回归测试')
    await waitFor(() => expect(fake.api.sendMessage).toHaveBeenCalledTimes(2))
    expect(fake.api.createSession).toHaveBeenCalledTimes(1)
    expect(fake.api.sendMessage).toHaveBeenCalledWith('sess-x', '继续：加一个回归测试')
  })

  it('daemon 事件按 run_id 路由到正确 Tab（多轮串台隔离）', async () => {
    render(<App />)
    submit('第一条消息')
    await waitFor(() => expect(fake.api.sendMessage).toHaveBeenCalledTimes(1))

    // 关键：run_id 已写入 runToTab 映射（sendMessage 返回后）
    await waitFor(() => fake.handlers.length > 0)

    // daemon 推送一条 run.started（携带 run_id）→ 应追加到当前 Tab，而非串到其它 Tab
    act(() => {
      fake.handlers[0]({ event: { type: 'run.started', content: 'daemon 回显的用户消息' }, session_id: null, run_id: 'run-x' })
      fake.handlers[0]({ event: { type: 'run.completed' }, session_id: null, run_id: 'run-x' })
    })

    await waitFor(() =>
      expect(screen.getByTestId('conversation')).toHaveTextContent('daemon 回显的用户消息')
    )
    // Tab 状态回到 active（不是 failed）
    expect(screen.getByTestId('tab')).toHaveAttribute('data-status', 'active')
  })
})
