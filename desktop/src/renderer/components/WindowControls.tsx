import { useState, useEffect } from 'react'
import './WindowControls.css'

interface WindowApi {
  isMaximized: () => Promise<boolean>
  onMaximizedChange: (cb: (v: boolean) => void) => () => void
  minimize: () => void
  maximizeToggle: () => void
  close: () => void
}

// Windows 原生窗口控件：最小化 / 最大化 / 关闭
// DESIGN.md §3.1：右侧窗口控件
export function WindowControls() {
  const [isMaximized, setIsMaximized] = useState(false)

  useEffect(() => {
    // 仅在 Electron + preload 注入 windowApi 时订阅；浏览器/截图场景跳过
    const api = (window as Window & { windowApi?: WindowApi }).windowApi
    if (!api) return
    api.isMaximized().then(setIsMaximized).catch(() => undefined)
    const unsubscribe = api.onMaximizedChange(setIsMaximized)
    return unsubscribe
  }, [])

  return (
    <div className="window-controls no-drag">
      {/* 最小化 */}
      <button
        className="window-btn"
        onClick={() => (window as Window & { windowApi?: WindowApi }).windowApi?.minimize()}
        aria-label="最小化"
        title="最小化"
      >
        <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
          <path d="M2 5h6" stroke="currentColor" strokeWidth="1" strokeLinecap="round" />
        </svg>
      </button>
      {/* 最大化 / 还原 */}
      <button
        className="window-btn"
        onClick={() => (window as Window & { windowApi?: WindowApi }).windowApi?.maximizeToggle()}
        aria-label={isMaximized ? '还原' : '最大化'}
        title={isMaximized ? '还原' : '最大化'}
      >
        {isMaximized ? (
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
            <rect x="2.5" y="3.5" width="5" height="4" rx="0.5" stroke="currentColor" strokeWidth="0.8" />
            <rect x="3.5" y="2.5" width="5" height="4" rx="0.5" stroke="currentColor" strokeWidth="0.8" fill="none" />
          </svg>
        ) : (
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
            <rect x="2" y="2" width="6" height="6" rx="0.8" stroke="currentColor" strokeWidth="0.8" fill="none" />
          </svg>
        )}
      </button>
      {/* 关闭 */}
      <button
        className="window-btn window-close"
        onClick={() => (window as Window & { windowApi?: WindowApi }).windowApi?.close()}
        aria-label="关闭"
        title="关闭"
      >
        <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
          <path d="M2.5 2.5l5 5M7.5 2.5l-5 5" stroke="currentColor" strokeWidth="1" strokeLinecap="round" />
        </svg>
      </button>
    </div>
  )
}
