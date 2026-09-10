/**
 * historyAdapter — 把 daemon get_history 返回的 Anthropic messages
 * 映射成 renderer 的 TimelineItem[]（D4.2 历史恢复）。
 *
 * 首版只抽取 user / assistant 文本块；tool_use / tool_result 等块忽略
 * （历史视图以对话为主）。content 可能是 string，也可能是 content block 数组。
 */
import type { TimelineItem } from '../mocks/types'

interface RawMessage {
  role?: string
  content?: unknown
}

/** 从 content（string 或 block 数组）中抽取纯文本。 */
function extractText(content: unknown): string {
  if (typeof content === 'string') return content.trim()
  if (Array.isArray(content)) {
    return content
      .map(b => {
        if (b && typeof b === 'object' && 'text' in b) {
          return String((b as Record<string, unknown>).text ?? '')
        }
        return ''
      })
      .join('')
      .trim()
  }
  return ''
}

/**
 * 把 daemon 历史消息转换成 UI timeline。
 * @param messages Anthropic messages 列表（[{role, content}, ...]）
 */
export function historyToTimeline(messages: unknown[]): TimelineItem[] {
  const items: TimelineItem[] = []
  let i = 0
  for (const raw of messages) {
    const msg = raw as RawMessage
    const role = msg?.role
    if (role !== 'user' && role !== 'assistant') continue
    const text = extractText(msg.content)
    if (!text) continue
    const id = `hist-${i++}`
    items.push(
      role === 'user'
        ? { kind: 'user', id, content: text }
        : { kind: 'assistant', id, content: text },
    )
  }
  return items
}
