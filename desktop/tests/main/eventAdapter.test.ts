// @vitest-environment node

import { describe, it, expect } from 'vitest'
import { toMockEvent, toMockEvents } from '../../src/main/eventAdapter'
import type { DaemonEvent } from '../../src/main/types'

describe('eventAdapter', () => {
  it('run.started → run.started(goal 作为 content)', () => {
    const e: DaemonEvent = { type: 'run.started', run_id: 'r1', goal: '总结 README', ts: 't' }
    expect(toMockEvent(e)).toEqual({ type: 'run.started', content: '总结 README' })
  })

  it('tool.call_started → tool.started（派生 target/args）', () => {
    const e: DaemonEvent = {
      type: 'tool.call_started',
      run_id: 'r1',
      tool_use_id: 'tu1',
      tool_name: 'Bash',
      params: { command: 'pytest -q', cwd: '/x' },
      ts: 't',
    }
    expect(toMockEvent(e)).toEqual({
      type: 'tool.started',
      tool: { id: 'tu1', name: 'Bash', state: 'running', target: 'pytest -q', args: { command: 'pytest -q', cwd: '/x' } },
    })
  })

  it('tool.call_finished → tool.finished', () => {
    const e: DaemonEvent = {
      type: 'tool.call_finished',
      run_id: 'r1',
      tool_use_id: 'tu1',
      tool_name: 'Bash',
      elapsed_ms: 2100,
      output: '5 passed',
      ts: 't',
    }
    expect(toMockEvent(e)).toEqual({ type: 'tool.finished', id: 'tu1', durationMs: 2100, result: '5 passed' })
  })

  it('tool.call_failed → tool.failed', () => {
    const e: DaemonEvent = {
      type: 'tool.call_failed',
      run_id: 'r1',
      tool_use_id: 'tu1',
      tool_name: 'Bash',
      error_class: 'runtime_error',
      error_message: 'boom',
      elapsed_ms: 50,
      ts: 't',
    }
    expect(toMockEvent(e)).toEqual({ type: 'tool.failed', id: 'tu1', durationMs: 50, error: 'boom' })
  })

  it('permission.requested → permission.requested（param_preview 作 target/reason）', () => {
    const e: DaemonEvent = {
      type: 'permission.requested',
      run_id: 'r1',
      tool_use_id: 'tu1',
      tool_name: 'Write',
      params: { path: 'a.py' },
      param_preview: '写入 a.py',
      session_id: 's1',
      ts: 't',
    }
    expect(toMockEvent(e)).toEqual({
      type: 'permission.requested',
      request: { tool: 'Write', target: '写入 a.py', reason: '写入 a.py', id: 'tu1' },
    })
  })

  it('permission.granted/denied → permission.resolved 归一化', () => {
    expect(toMockEvent({ type: 'permission.granted', run_id: 'r', tool_use_id: 't', decision: 'always_allow', ts: 't' })).toEqual({
      type: 'permission.resolved',
      decision: 'allowed',
    })
    expect(toMockEvent({ type: 'permission.denied', run_id: 'r', tool_use_id: 't', decision: 'deny_once', ts: 't' })).toEqual({
      type: 'permission.resolved',
      decision: 'denied',
    })
  })

  it('run.finished success/failed → run.completed / run.failed', () => {
    expect(toMockEvent({ type: 'run.finished', run_id: 'r', status: 'success', steps: 2, ts: 't' })).toEqual({
      type: 'run.completed',
    })
    expect(
      toMockEvent({ type: 'run.finished', run_id: 'r', status: 'failed', reason: 'max steps', steps: 2, ts: 't' })
    ).toEqual({ type: 'run.failed', reason: 'max steps' })
  })

  it('llm.token → assistant.token', () => {
    expect(toMockEvent({ type: 'llm.token', run_id: 'r', token: 'Hello', ts: 't' })).toEqual({
      type: 'assistant.token',
      token: 'Hello',
    })
  })

  it('无 UI 含义的事件 → null（step / usage / log / session 元数据 / subagent 等）', () => {
    const noise: DaemonEvent[] = [
      { type: 'step.started', run_id: 'r', step: 1, ts: 't' },
      { type: 'step.finished', run_id: 'r', step: 1, ts: 't' },
      { type: 'llm.usage', run_id: 'r', input_tokens: 1, output_tokens: 2, cache_read_input_tokens: 0, cache_creation_input_tokens: 0, ts: 't' },
      { type: 'log.line', run_id: 'r', level: 'INFO', source: 'x', message: 'm', ts: 't' },
      { type: 'session.message_received', session_id: 's', content: 'hi', ts: 't' },
      { type: 'session.created', session_id: 's', mode: 'chat', ts: 't' },
      { type: 'session.resumed', session_id: 's', ts: 't' },
      { type: 'session.closed', session_id: 's', ts: 't' },
      { type: 'session.waiting_for_input', session_id: 's', last_run_id: 'r', ts: 't' },
      { type: 'context.compacted', session_id: 's', run_id: 'r', original_tokens: 1, summary_tokens: 2, ts: 't' },
      { type: 'subagent.started', run_id: 'r', parent_run_id: 'p', description: 'd', ts: 't' },
      { type: 'subagent.finished', run_id: 'r', parent_run_id: 'p', status: 'success', ts: 't' },
      { type: 'skill.invoked', skill_name: 'k', arguments: 'a', run_id: 'r', ts: 't' },
      { type: 'core.started', listen_addr: '127.0.0.1:7437', version: '0.2.0' },
    ]
    for (const e of noise) expect(toMockEvent(e)).toBeNull()
  })

  it('toMockEvents 过滤掉 null', () => {
    const out = toMockEvents([
      { type: 'log.line', run_id: 'r', level: 'INFO', source: 'x', message: 'm', ts: 't' },
      { type: 'run.started', run_id: 'r', goal: 'g', ts: 't' },
      { type: 'llm.token', run_id: 'r', token: 'x', ts: 't' },
    ])
    expect(out).toEqual([
      { type: 'run.started', content: 'g' },
      { type: 'assistant.token', token: 'x' },
    ])
  })
})
