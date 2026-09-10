import type { ConnectionState } from '../../mocks/types'
import { connectionDotVar, connectionLabel } from '../../stores/uiStore'
import './StatusBar.css'

interface StatusBarProps {
  connection: ConnectionState
  running?: boolean
  onStartService?: () => void
  onRetry?: () => void
}

/**
 * 底部状态栏 — 极窄，只显示连接状态。
 * connected 时保持安静（DESIGN.md §12.1：正常即静默）。
 */
export function StatusBar({ connection, running = false, onStartService, onRetry }: StatusBarProps) {
  const showActions = connection === 'disconnected' || connection === 'error'

  return (
    <div className="status-bar" data-testid="status-bar" data-connection={connection}>
      <div className="status-left">
        <span className="status-dot" style={{ background: connectionDotVar(connection) }} />
        <span className="status-text">{connectionLabel(connection)}</span>
        {showActions && (
          <>
            <button className="status-btn" onClick={onStartService} data-testid="start-service">
              启动服务
            </button>
            <button className="status-btn" onClick={onRetry} data-testid="retry-connection">
              重试连接
            </button>
          </>
        )}
      </div>

      {running && connection === 'connected' && (
        <div className="status-right">
          <span className="status-run-text">运行中</span>
        </div>
      )}
    </div>
  )
}
