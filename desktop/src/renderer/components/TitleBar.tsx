import type { SessionTab } from '../mocks/types'
import { WindowControls } from './WindowControls'
import { TabStrip } from './TabStrip'
import './TitleBar.css'

interface TitleBarProps {
  tabs: SessionTab[]
  activeTabId: string
  onNewSession: () => void
  onCloseTab: (tabId: string) => void
  onSelectTab: (tabId: string) => void
  onToggleSidebar: () => void
}

export function TitleBar({
  tabs, activeTabId, onNewSession, onCloseTab, onSelectTab, onToggleSidebar
}: TitleBarProps) {
  return (
    <div className="titlebar drag-region">
      <div className="titlebar-left no-drag">
        {/* 汉堡菜单 */}
        <button
          className="titlebar-icon-btn"
          onClick={onToggleSidebar}
          aria-label="侧栏"
          data-testid="toggle-sidebar"
        >
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
            <path d="M2 4h12M2 8h12M2 12h12" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/>
          </svg>
        </button>
        {/* 应用图标 — 方块 */}
        <div className="titlebar-brand" aria-hidden="true">
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
            <rect x="2" y="2" width="12" height="12" rx="3" stroke="currentColor" strokeWidth="1.4"/>
            <rect x="5" y="5" width="6" height="6" rx="1" fill="currentColor" opacity="0.3"/>
          </svg>
        </div>
      </div>

      <div className="titlebar-tabs no-drag">
        <TabStrip
          tabs={tabs}
          activeTabId={activeTabId}
          onCloseTab={onCloseTab}
          onSelectTab={onSelectTab}
          onNewSession={onNewSession}
        />
      </div>

      {/* 右侧：下载按钮 + WindowControls */}
      <div className="titlebar-right no-drag">
        <button className="titlebar-icon-btn" title="同步" aria-label="同步">
          <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
            <path d="M3 7h8M7 3v8" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/>
            <path d="M9 4l-2-2-2 2M5 10l2 2 2-2" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round"/>
          </svg>
        </button>
        <WindowControls />
      </div>
    </div>
  )
}
