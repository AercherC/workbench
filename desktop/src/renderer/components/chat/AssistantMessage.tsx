import './chat.css'

interface AssistantMessageProps {
  content: string
}

/** Assistant 消息 — 无气泡卡片，仅 label + 正文 */
export function AssistantMessage({ content }: AssistantMessageProps) {
  return (
    <div className="msg msg-assistant">
      <div className="msg-label">KamaClaude</div>
      <div className="msg-content">{content}</div>
    </div>
  )
}
