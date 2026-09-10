import './chat.css'

interface UserMessageProps {
  content: string
}

/** 用户消息 — 无气泡卡片，仅 label + 正文（DESIGN.md §3.3） */
export function UserMessage({ content }: UserMessageProps) {
  return (
    <div className="msg msg-user">
      <div className="msg-label">You</div>
      <div className="msg-content">{content}</div>
    </div>
  )
}
