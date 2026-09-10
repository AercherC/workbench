import { describe, it, expect } from 'vitest'
import { applyEvent, applyEvents, isBusy, tabStatusFor } from '@renderer/stores/runStore'
import { emptySession } from '@renderer/mocks/mockScenarios'
import {
  sendScript, allowScript, denyScript, failingScript,
  readTool, bashToolSuccess, samplePermission
} from '@renderer/mocks/mockEvents'
import type { SessionState } from '@renderer/mocks/types'

let n = 0
const seqId = () => `id-${++n}`

const fresh = (): SessionState => emptySession('s1')

describe('runStore — RunState 迁移', () => {
  it('run.started 追加用户消息并进入 running', () => {
    const s = applyEvent(fresh(), { type: 'run.started', content: '修复 Session 恢复逻辑' }, seqId)
    expect(s.runState).toBe('running')
    expect(s.isDraft).toBe(false)
    expect(s.timeline).toHaveLength(1)
    expect(s.timeline[0]).toMatchObject({ kind: 'user', content: '修复 Session 恢复逻辑' })
  })

  it('session.renamed 只改标题', () => {
    const s = applyEvent(fresh(), { type: 'session.renamed', title: '新标题' }, seqId)
    expect(s.title).toBe('新标题')
    expect(s.runState).toBe('idle')
  })

  it('assistant.token 增量追加到最后一条 assistant 消息；无则新建', () => {
    let s = applyEvent(fresh(), { type: 'assistant.message', content: '我先看' }, seqId)
    s = applyEvent(s, { type: 'assistant.token', token: '一下' }, seqId)
    s = applyEvent(s, { type: 'assistant.token', token: '代码' }, seqId)
    const last = s.timeline[s.timeline.length - 1]
    expect(last.kind).toBe('assistant')
    if (last.kind === 'assistant') expect(last.content).toBe('我先看一下代码')

    // 当前没有任何 assistant 消息时，token 应新建一条
    const s2 = applyEvent(fresh(), { type: 'assistant.token', token: 'Hi' }, seqId)
    expect(s2.timeline).toHaveLength(1)
    expect(s2.timeline[0]).toMatchObject({ kind: 'assistant', content: 'Hi' })
  })

  it('tool.started 追加 running 工具', () => {
    const s = applyEvent(fresh(), { type: 'tool.started', tool: readTool() }, seqId)
    expect(s.timeline).toHaveLength(1)
    expect(s.timeline[0].kind).toBe('tool')
    if (s.timeline[0].kind === 'tool') expect(s.timeline[0].tool.state).toBe('running')
  })

  it('tool.finished 把工具置为 success 并写入耗时与结果', () => {
    let s = applyEvent(fresh(), { type: 'tool.started', tool: readTool() }, seqId)
    s = applyEvent(s, { type: 'tool.finished', id: 't-read', durationMs: 42, result: 'ok' }, seqId)
    const tool = s.timeline[0]
    if (tool.kind !== 'tool') throw new Error('expected tool')
    expect(tool.tool.state).toBe('success')
    expect(tool.tool.durationMs).toBe(42)
    expect(tool.tool.result).toBe('ok')
  })

  it('tool.failed 把工具置为 failed 并写入错误', () => {
    let s = applyEvent(fresh(), { type: 'tool.started', tool: bashToolSuccess() }, seqId)
    s = applyEvent(s, { type: 'tool.failed', id: 't-bash', durationMs: 900, error: 'boom' }, seqId)
    const tool = s.timeline[0]
    if (tool.kind !== 'tool') throw new Error('expected tool')
    expect(tool.tool.state).toBe('failed')
    expect(tool.tool.error).toBe('boom')
  })

  it('permission.requested 进入 awaiting_permission', () => {
    const s = applyEvent(fresh(), { type: 'permission.requested', request: samplePermission }, seqId)
    expect(s.runState).toBe('awaiting_permission')
    expect(s.permission).toEqual(samplePermission)
  })

  it('permission.resolved(allowed) 回到 running 并清空权限', () => {
    let s = applyEvent(fresh(), { type: 'permission.requested', request: samplePermission }, seqId)
    s = applyEvent(s, { type: 'permission.resolved', decision: 'allowed' }, seqId)
    expect(s.runState).toBe('running')
    expect(s.permission).toBeUndefined()
  })

  it('permission.resolved(denied) 进入 failed 并给出原因', () => {
    let s = applyEvent(fresh(), { type: 'permission.requested', request: samplePermission }, seqId)
    s = applyEvent(s, { type: 'permission.resolved', decision: 'denied' }, seqId)
    expect(s.runState).toBe('failed')
    expect(s.permission).toBeUndefined()
    expect(s.errorMessage).toBe('权限被拒绝，任务未完成。')
  })

  it('run.completed 进入 success', () => {
    const s = applyEvent(fresh(), { type: 'run.completed' }, seqId)
    expect(s.runState).toBe('success')
  })

  it('run.failed 进入 failed 并记录原因', () => {
    const s = applyEvent(fresh(), { type: 'run.failed', reason: '测试仍有 2 个失败。' }, seqId)
    expect(s.runState).toBe('failed')
    expect(s.errorMessage).toBe('测试仍有 2 个失败。')
  })

  it('run.stopped 回到 idle（可再次提交）', () => {
    let s = applyEvent(fresh(), { type: 'run.started', content: 'x' }, seqId)
    s = applyEvent(s, { type: 'run.stopped' }, seqId)
    expect(s.runState).toBe('idle')
  })

  it('run.reset 清掉失败原因', () => {
    let s = applyEvent(fresh(), { type: 'run.failed', reason: 'x' }, seqId)
    s = applyEvent(s, { type: 'run.reset' }, seqId)
    expect(s.runState).toBe('idle')
    expect(s.errorMessage).toBeUndefined()
  })

  it('connection.changed 不影响单个会话', () => {
    const before = fresh()
    const after = applyEvent(before, { type: 'connection.changed', state: 'disconnected' }, seqId)
    expect(after).toBe(before)
  })
})

describe('runStore — isBusy / tabStatusFor', () => {
  it('isBusy 只在 running / awaiting_permission / stopping 为真', () => {
    expect(isBusy('idle')).toBe(false)
    expect(isBusy('success')).toBe(false)
    expect(isBusy('failed')).toBe(false)
    expect(isBusy('running')).toBe(true)
    expect(isBusy('awaiting_permission')).toBe(true)
    expect(isBusy('stopping')).toBe(true)
  })

  it('tabStatusFor 映射失败 / 运行 / 静默', () => {
    expect(tabStatusFor({ ...fresh(), runState: 'failed' })).toBe('failed')
    expect(tabStatusFor({ ...fresh(), runState: 'running' })).toBe('running')
    expect(tabStatusFor({ ...fresh(), runState: 'awaiting_permission' })).toBe('running')
    expect(tabStatusFor({ ...fresh(), runState: 'success' })).toBe('active')
    expect(tabStatusFor({ ...fresh(), runState: 'idle' })).toBe('active')
  })
})

describe('runStore — 完整脚本折叠', () => {
  const events = <T extends { event: unknown }>(script: T[]) =>
    script.map(s => s.event as never)

  it('sendScript 折叠到 awaiting_permission', () => {
    const s = applyEvents(fresh(), events(sendScript('修复 Session 恢复逻辑')), seqId)
    expect(s.runState).toBe('awaiting_permission')
    expect(s.permission).toEqual(samplePermission)
    expect(s.title).toBe('修复 Session 恢复逻辑')
  })

  it('sendScript + allowScript 折叠到 success，且最终消息排在工具之后', () => {
    const s = applyEvents(
      fresh(),
      [...events(sendScript('修复 Session 恢复逻辑')), ...events(allowScript())],
      seqId
    )
    expect(s.runState).toBe('success')
    expect(s.permission).toBeUndefined()

    const kinds = s.timeline.map(i => i.kind)
    const lastAssistant = kinds.lastIndexOf('assistant')
    const lastTool = kinds.lastIndexOf('tool')
    expect(lastTool).toBeLessThan(lastAssistant)

    const tools = s.timeline.filter(i => i.kind === 'tool')
    expect(tools).toHaveLength(3)
    expect(tools.every(t => t.kind === 'tool' && t.tool.state === 'success')).toBe(true)
  })

  it('sendScript + denyScript 折叠到 failed', () => {
    const s = applyEvents(
      fresh(),
      [...events(sendScript('x')), ...events(denyScript())],
      seqId
    )
    expect(s.runState).toBe('failed')
    expect(s.errorMessage).toBe('权限被拒绝，任务未完成。')
  })

  it('failingScript 走 running → tool failed → run failed', () => {
    const s = applyEvents(fresh(), events(failingScript('优化 Context 压缩策略')), seqId)
    expect(s.runState).toBe('failed')
    expect(s.errorMessage).toBe('测试仍有 2 个失败。')
    const bash = s.timeline.find(i => i.kind === 'tool' && i.tool.name === 'Bash')
    expect(bash && bash.kind === 'tool' && bash.tool.state).toBe('failed')
  })
})
