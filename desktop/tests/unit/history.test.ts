import { describe, it, expect } from 'vitest'
import { historyToTimeline } from '@renderer/lib/history'

/**
 * historyToTimeline（D4.2）— 把 daemon get_history 的 Anthropic messages
 * 转成 UI TimelineItem[]。只抽 user/assistant 文本，忽略 tool 块与空文本。
 */
describe('historyToTimeline（D4.2 历史适配器）', () => {
  it('string content → user/assistant 条目', () => {
    const tl = historyToTimeline([
      { role: 'user', content: '你好' },
      { role: 'assistant', content: '已读 README' },
    ])
    expect(tl).toEqual([
      { kind: 'user', id: 'hist-0', content: '你好' },
      { kind: 'assistant', id: 'hist-1', content: '已读 README' },
    ])
  })

  it('content 为 block 数组 → 抽取 text（并 trim）', () => {
    const tl = historyToTimeline([
      { role: 'user', content: 'hi' },
      { role: 'assistant', content: [{ type: 'text', text: '  hello world  ' }] },
    ])
    expect(tl[1]).toEqual({ kind: 'assistant', id: 'hist-1', content: 'hello world' })
  })

  it('忽略 system / tool 角色与空文本，只保留真实对话', () => {
    const tl = historyToTimeline([
      { role: 'system', content: 'you are helpful' },
      { role: 'user', content: [{ type: 'tool_result', content: 'x' }] }, // 无 text key → 跳过
      { role: 'assistant', content: '   ' },                               // 空文本 → 跳过
      { role: 'user', content: '真实问题' },
    ])
    expect(tl).toHaveLength(1)
    expect(tl[0]).toMatchObject({ kind: 'user', content: '真实问题' })
  })

  it('空历史 → 空 timeline', () => {
    expect(historyToTimeline([])).toEqual([])
  })
})
