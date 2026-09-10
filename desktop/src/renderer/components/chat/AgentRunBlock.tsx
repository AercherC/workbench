import type { TimelineItem } from '../../mocks/types'
import { UserMessage } from './UserMessage'
import { AssistantMessage } from './AssistantMessage'
import { ToolCallCard } from './ToolCallCard'
import './chat.css'

interface AgentRunBlockProps {
  /** 一次 run 的完整有序时间线 */
  items: TimelineItem[]
}

/**
 * Agent Run Block — 把消息与工具调用按真实发生顺序渲染。
 * D2 之前 UI 是先渲染全部消息再渲染工具列表，导致「已完成」排在工具卡片之前。
 */
export function AgentRunBlock({ items }: AgentRunBlockProps) {
  return (
    <div className="agent-run-block">
      {items.map(item => {
        switch (item.kind) {
          case 'user':
            return <UserMessage key={item.id} content={item.content} />
          case 'assistant':
            return <AssistantMessage key={item.id} content={item.content} />
          case 'tool':
            return <ToolCallCard key={item.id} tool={item.tool} />
        }
      })}
    </div>
  )
}

