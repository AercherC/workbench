import type { SessionSummary, HistoryLoadState } from '../mocks/types'
import './SidebarDrawer.css'

interface SidebarDrawerProps {
  open: boolean
  onClose: () => void
  onNewSession: () => void
  /** 历史会话摘要列表（D4.2，来自 daemon session.list） */
  recentSessions: SessionSummary[]
  /** 历史加载状态 */
  historyState: HistoryLoadState
  /** 正在恢复的会话 id（D5：轻量 loading，取代此前伪造的「正在恢复会话…」消息） */
  resumingId?: string | null
  /** 点击历史会话 → resume + get_history */
  onResume: (sessionId: string) => void
  /** 打开设置面板 */
  onOpenSettings: () => void
  onLoadFailed?: () => void
  onLoadDisconnected?: () => void
}

// Sidebar Drawer — 默认收起，overlay 展开。D4.3 起移除 Search History，仅保留
// New Session / Recent / Settings。D4.2 起 Recent 来自真实 daemon session.list。
export function SidebarDrawer({
  open, onClose, onNewSession, recentSessions, historyState, resumingId = null, onResume,
  onOpenSettings, onLoadFailed, onLoadDisconnected
}: SidebarDrawerProps) {
  return (
    <>
      {open && (
        <div
          className="sidebar-overlay"
          onClick={onClose}
          aria-hidden="true"
          data-testid="sidebar-overlay"
        />
      )}
      <aside
        className={`sidebar-drawer ${open ? 'open' : ''}`}
        aria-hidden={!open}
        data-testid="sidebar-drawer"
      >
        <div className="sidebar-section">
          <button
            className="sidebar-item primary"
            onClick={() => { onNewSession(); onClose() }}
            data-testid="sidebar-new-session"
          >
            新建会话
          </button>
        </div>

        <div className="sidebar-divider" />

        <div className="sidebar-section sidebar-recent">
          <div className="sidebar-label">最近会话</div>
          {historyState === 'loading' && (
            <div className="sidebar-hint" data-testid="recent-loading">加载中…</div>
          )}
          {historyState === 'failed' && (
            <button
              className="sidebar-item"
              data-testid="recent-failed"
              onClick={() => { /* 由 App 重新拉取 */ }}
            >历史加载失败</button>
          )}
          {historyState === 'empty' && (
            <div className="sidebar-hint" data-testid="recent-empty">暂无历史对话</div>
          )}
          {historyState === 'loaded' && recentSessions.length > 0 && (
            <ul className="sidebar-session-list">
              {recentSessions.map(s => (
                <li key={s.session_id}>
                  <button
                    className={`sidebar-session-item ${resumingId === s.session_id ? 'resuming' : ''}`}
                    data-testid="recent-session"
                    disabled={resumingId === s.session_id}
                    onClick={() => { onResume(s.session_id); onClose() }}
                  >
                    <span className="sidebar-session-title">{s.title || '未命名会话'}</span>
                    {resumingId === s.session_id && (
                      <span className="sidebar-session-loading" data-testid="recent-resuming">载入中…</span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>

        {/* D2 演示场景入口（仅 mock 模式可见，真实 daemon 下仍可作为调试入口） */}
        <div className="sidebar-divider" />
        <div className="sidebar-section">
          <div className="sidebar-label">演示场景</div>
          <button className="sidebar-item" onClick={() => { onLoadFailed?.(); onClose() }}>
            加载失败场景
          </button>
          <button className="sidebar-item" onClick={() => { onLoadDisconnected?.(); onClose() }}>
            断开连接
          </button>
        </div>

        <div className="sidebar-spacer" />
        <div className="sidebar-section">
          <button
            className="sidebar-item"
            data-testid="sidebar-settings"
            onClick={() => { onOpenSettings(); onClose() }}
          >
            设置
          </button>
        </div>
      </aside>
    </>
  )
}
