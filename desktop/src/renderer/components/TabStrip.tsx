import type { SessionTab } from '../mocks/types'
import './TabStrip.css'

interface TabStripProps {
  tabs: SessionTab[]
  activeTabId: string
  onCloseTab: (tabId: string) => void
  onSelectTab: (tabId: string) => void
  onNewSession: () => void
}

export function TabStrip({ tabs, activeTabId, onCloseTab, onSelectTab, onNewSession }: TabStripProps) {
  return (
    <div className="tab-strip">
      {tabs.map(tab => (
        <div
          key={tab.id}
          className={`tab-item ${tab.id === activeTabId ? 'active' : ''} ${tab.status}`}
          onClick={() => onSelectTab(tab.id)}
          role="tab"
          aria-selected={tab.id === activeTabId}
          data-testid="tab"
          data-tab-id={tab.id}
          data-status={tab.status}
        >
          {tab.status === 'running' && <span className="tab-dot running" />}
          {tab.status === 'failed' && <span className="tab-dot failed" />}
          {/* 编辑图标 — 参考 OpenCode */}
          <svg width="12" height="12" viewBox="0 0 12 12" fill="none" className="tab-edit-icon">
            <path d="M1 3h5.5l4 4v5H1z M6.5 3L10 6.5 M8.5 1.5l2 2" stroke="currentColor" strokeWidth="0.9" strokeLinejoin="round"/>
          </svg>
          <span className="tab-title">{tab.title}</span>
          <button
            className="tab-close"
            onClick={(e) => { e.stopPropagation(); onCloseTab(tab.id) }}
            aria-label={`关闭 ${tab.title}`}
            data-testid="tab-close"
          >
            <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
              <path d="M2 2l6 6M8 2l-6 6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/>
            </svg>
          </button>
        </div>
      ))}
      <button className="tab-new" onClick={onNewSession} aria-label="新建会话" title="新建会话">
        <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
          <path d="M6 2v8M2 6h8" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/>
        </svg>
      </button>
    </div>
  )
}
