import './SendStopButton.css'

interface SendStopButtonProps {
  running: boolean
  canSend: boolean
  onSend: () => void
  onStop: () => void
}

/** 发送 / 停止 — 同一位置互斥出现（D2 §S3：Send → Stop） */
export function SendStopButton({ running, canSend, onSend, onStop }: SendStopButtonProps) {
  if (running) {
    return (
      <button
        className="composer-stop"
        onClick={onStop}
        aria-label="停止"
        data-testid="stop-button"
      >
        <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
          <rect x="3" y="3" width="6" height="6" rx="1" fill="currentColor"/>
        </svg>
      </button>
    )
  }
  return (
    <button
      className="composer-send"
      onClick={onSend}
      disabled={!canSend}
      aria-label="发送"
      data-testid="send-button"
    >
      <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
        <path d="M7 12V2M3 6l4-4 4 4" stroke="currentColor" strokeWidth="1.6"
              strokeLinecap="round" strokeLinejoin="round"/>
      </svg>
    </button>
  )
}
