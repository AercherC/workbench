// @vitest-environment node

import { describe, it, expect, vi } from 'vitest'
import { DaemonRpc } from '../../src/main/daemonRpc'
import type { DaemonEvent } from '../../src/main/types'

/**
 * 极简 fake KamaClient：只实现 DaemonRpc 用到的两个方法
 * （sendCommand / on），并记录调用与允许手动 emit 事件。
 */
class FakeKamaClient {
  sent: { method: string; params: Record<string, unknown> }[] = []
  private eventCbs: ((e: DaemonEvent) => void)[] = []

  sendCommand(method: string, params: Record<string, unknown>) {
    this.sent.push({ method, params })
    // 返回与 daemon 协议一致的占位结果（按方法给最小可解析结构）
    switch (method) {
      case 'core.ping':
        return Promise.resolve({ server_version: '1.2.3', uptime_ms: 10, received_at: 't' })
      case 'agent.run':
        return Promise.resolve({ run_id: 'run-1' })
      case 'event.subscribe':
        return Promise.resolve({ subscription_id: 'sub-1', replayed_count: 0 })
      case 'session.create':
        return Promise.resolve({ session_id: 's-1', status: 'active' })
      case 'session.list':
        return Promise.resolve({ sessions: [] })
      case 'session.resume':
        return Promise.resolve({ session_id: 's-1', status: 'active' })
      case 'session.send_message':
        return Promise.resolve({ run_id: 'run-2' })
      case 'session.get_history':
        return Promise.resolve({ messages: [] })
      case 'session.close':
        return Promise.resolve({ status: 'closed' })
      case 'permission.respond':
        return Promise.resolve({ ok: true })
      case 'session.compact':
        return Promise.resolve({ summary_tokens: 1, saved_tokens: 2 })
      default:
        return Promise.resolve(null)
    }
  }

  on(event: string, cb: (e: DaemonEvent) => void) {
    if (event === 'event') this.eventCbs.push(cb)
    return () => {
      this.eventCbs = this.eventCbs.filter((c) => c !== cb)
    }
  }

  emit(e: DaemonEvent) {
    for (const cb of this.eventCbs) cb(e)
  }
}

describe('DaemonRpc 命令层', () => {
  it('ping 转发 core.ping 并透传 result', async () => {
    const c = new FakeKamaClient()
    const rpc = new DaemonRpc(c as any)
    const r = await rpc.ping()
    expect(c.sent[0]).toEqual({ method: 'core.ping', params: { client: 'kamaclaude-desktop' } })
    expect(r.server_version).toBe('1.2.3')
  })

  it('runAgent 转发 agent.run，保留 run_id', async () => {
    const c = new FakeKamaClient()
    const rpc = new DaemonRpc(c as any)
    const r = await rpc.runAgent('你好')
    expect(c.sent[0]).toEqual({
      method: 'agent.run',
      params: { goal: '你好', workspace_path: process.cwd() },
    })
    expect(r.run_id).toBe('run-1')
  })

  it('subscribe 带默认 scope=global 与 replay_from_run=null', async () => {
    const c = new FakeKamaClient()
    const rpc = new DaemonRpc(c as any)
    await rpc.subscribe(['*'])
    expect(c.sent[0]).toEqual({
      method: 'event.subscribe',
      params: { topics: ['*'], scope: 'global', replay_from_run: null },
    })
  })

  it('createSession 默认 mode=chat', async () => {
    const c = new FakeKamaClient()
    const rpc = new DaemonRpc(c as any)
    await rpc.createSession()
    expect(c.sent[0]).toEqual({
      method: 'session.create',
      params: { mode: 'chat', title: '', workspace_path: process.cwd() },
    })
  })

  it('listSessions 用空 params', async () => {
    const c = new FakeKamaClient()
    const rpc = new DaemonRpc(c as any)
    await rpc.listSessions()
    expect(c.sent[0]).toEqual({ method: 'session.list', params: {} })
  })

  it('resumeSession / sendMessage / getHistory / closeSession 透传 session_id', async () => {
    const c = new FakeKamaClient()
    const rpc = new DaemonRpc(c as any)
    await rpc.resumeSession('s-9')
    await rpc.sendMessage('s-9', 'hi')
    await rpc.getHistory('s-9')
    await rpc.closeSession('s-9')
    expect(c.sent.map((s) => s.method)).toEqual([
      'session.resume', 'session.send_message', 'session.get_history', 'session.close',
    ])
    expect(c.sent[1].params).toEqual({ session_id: 's-9', content: 'hi' })
  })

  it('respondPermission 透传 tool_use_id 与 decision', async () => {
    const c = new FakeKamaClient()
    const rpc = new DaemonRpc(c as any)
    await rpc.respondPermission('tu-1', 'allow_once')
    expect(c.sent[0]).toEqual({
      method: 'permission.respond',
      params: { tool_use_id: 'tu-1', decision: 'allow_once' },
    })
  })

  it('compactSession 透传 session_id 与 focus', async () => {
    const c = new FakeKamaClient()
    const rpc = new DaemonRpc(c as any)
    await rpc.compactSession('s-9', '保留测试结论')
    expect(c.sent[0]).toEqual({
      method: 'session.compact',
      params: { session_id: 's-9', focus: '保留测试结论' },
    })
  })

  it('onMockEvent 把 daemon event 经 eventAdapter 转成 MockEvent 后回调', async () => {
    const c = new FakeKamaClient()
    const rpc = new DaemonRpc(c as any)
    const received: unknown[] = []
    rpc.onMockEvent((e) => received.push(e))
    expect(received).toHaveLength(0)
    // 有 UI 含义的事件 → 转换
    c.emit({ type: 'run.started', run_id: 'r', goal: '目标A', ts: 't' })
    // 噪音事件（如 step.started）应被丢弃
    c.emit({ type: 'step.started', run_id: 'r', step: 1, ts: 't' } as DaemonEvent)
    expect(received).toHaveLength(1)
    expect(received[0]).toEqual({ type: 'run.started', content: '目标A' })
  })

  it('onMockEvent 在 client 未订阅 event 时不抛错', async () => {
    const c = new FakeKamaClient()
    const rpc = new DaemonRpc(c as any)
    const spy = vi.fn()
    rpc.onMockEvent(spy)
    // 没有任何事件到达时不回调
    expect(spy).not.toHaveBeenCalled()
  })
})
