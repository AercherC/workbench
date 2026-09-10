import { useState } from 'react'
import type { ToolCall } from '../../mocks/types'
import './chat.css'

interface ToolCallCardProps {
  tool: ToolCall
}

// 工具调用卡片 — 默认折叠，可展开看 Arguments/Result/Error
export function ToolCallCard({ tool }: ToolCallCardProps) {
  const [expanded, setExpanded] = useState(tool.expanded ?? false)
  const isRunning = tool.state === 'running'
  const isFailed = tool.state === 'failed'
  const isSuccess = tool.state === 'success'

  return (
    <div className={`tool-card ${tool.state}`} data-testid="tool-card" data-state={tool.state}>
      <button
        className="tool-row"
        onClick={() => setExpanded(e => !e)}
        aria-expanded={expanded}
        data-testid="tool-row"
      >
        <span className="tool-icon">
          {isRunning && (
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
              <path d="M3 6l2 2 4-4" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round" opacity="0.4"/>
            </svg>
          )}
          {isSuccess && (
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
              <path d="M2.5 6.5l2.5 2.5 4.5-5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round"/>
            </svg>
          )}
          {isFailed && (
            <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
              <path d="M3 3l6 6M9 3l-6 6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/>
            </svg>
          )}
        </span>
        <span className="tool-name">{tool.name}</span>
        <span className="tool-target mono">{tool.target}</span>
        {tool.durationMs != null && (
          <span className="tool-duration">{formatDuration(tool.durationMs)}</span>
        )}
        <span className={`tool-chevron ${expanded ? 'open' : ''}`}>
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
            <path d="M2.5 4l2.5 2.5L7.5 4" stroke="currentColor" strokeWidth="1" strokeLinecap="round" strokeLinejoin="round"/>
          </svg>
        </span>
      </button>

      {expanded && (
        <div className="tool-detail" data-testid="tool-detail">
          {tool.args && Object.keys(tool.args).length > 0 && (
            <div className="tool-detail-row">
              <span className="tool-detail-label">Arguments</span>
              <span className="tool-detail-value mono">
                {Object.entries(tool.args).map(([k, v]) => `${k}: ${v}`).join(', ')}
              </span>
            </div>
          )}
          {tool.target && (
            <div className="tool-detail-row">
              <span className="tool-detail-label">Target</span>
              <span className="tool-detail-value mono">{tool.target}</span>
            </div>
          )}
          {tool.durationMs != null && (
            <div className="tool-detail-row">
              <span className="tool-detail-label">Duration</span>
              <span className="tool-detail-value">{formatDuration(tool.durationMs)}</span>
            </div>
          )}
          {tool.result && (
            <div className="tool-detail-row">
              <span className="tool-detail-label">Result</span>
              <pre className="tool-detail-output mono">{truncate(tool.result, 400)}</pre>
            </div>
          )}
          {tool.error && (
            <div className="tool-detail-row">
              <span className="tool-detail-label">Error</span>
              <pre className="tool-detail-output error mono">{truncate(tool.error, 400)}</pre>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function formatDuration(ms: number): string {
  if (ms < 1000) return `${ms}ms`
  return `${(ms / 1000).toFixed(1)}s`
}

function truncate(s: string, max: number): string {
  return s.length > max ? s.slice(0, max) + '…' : s
}
