import { useState, useRef, useEffect } from 'react'
import type { WorkspaceRef } from '../../mocks/types'
import './ProjectPicker.css'

interface ProjectPickerProps {
  /** 当前 workspace；null = 默认工作目录 */
  workspace: WorkspaceRef | null
  /** 最近选择过的 workspace（Recent 列表） */
  recent?: WorkspaceRef[]
  /** 选中某个 workspace */
  onSelect?: (ws: WorkspaceRef) => void
  /** 打开原生文件夹选择器（Electron Main dialog.showOpenDialog） */
  onOpenFolder?: () => void
  /** 清除当前 workspace，回退默认目录 */
  onUseDefault?: () => void
}

// Workspace Picker — D4.4：展示 name/path/git，支持原生选择文件夹、Recent、Use Default。
// 非必填：null 表示继续使用 daemon 默认工作目录。
export function ProjectPicker({
  workspace, recent = [], onSelect, onOpenFolder, onUseDefault
}: ProjectPickerProps) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const active = workspace
  const branch = active?.git ? (active.git.dirty ? `*${active.git.branch}` : active.git.branch) : null

  return (
    <div className="project-picker" ref={ref}>
      <button
        className="project-trigger"
        onClick={() => setOpen(o => !o)}
        aria-haspopup="menu"
        aria-expanded={open}
        data-testid="workspace-trigger"
      >
        <span className="project-icon">
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
            <path d="M1.5 2.5h2.5l1 1.5h3.5v3.5H1.5z M1.5 4h7" stroke="currentColor" strokeWidth="0.9" strokeLinejoin="round"/>
          </svg>
        </span>
        <span className="project-name">{active?.name ?? '默认工作区'}</span>
        <span className="project-sep">/</span>
        <span className="git-icon">
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
            <circle cx="2" cy="2" r="0.9" stroke="currentColor" strokeWidth="0.8"/>
            <circle cx="2" cy="7" r="0.9" stroke="currentColor" strokeWidth="0.8"/>
            <circle cx="7" cy="4.5" r="0.9" stroke="currentColor" strokeWidth="0.8"/>
            <path d="M2 3v3M2 4.5h3.5" stroke="currentColor" strokeWidth="0.8"/>
          </svg>
        </span>
        <span className="git-branch">{branch ?? '无 Git'}</span>
        <svg width="8" height="8" viewBox="0 0 8 8" fill="none"
             style={{ transform: open ? 'rotate(180deg)' : 'none', transition: 'transform 120ms' }}>
          <path d="M1.5 3l2.5 2.5L6.5 3" stroke="currentColor" strokeWidth="1" strokeLinecap="round" strokeLinejoin="round"/>
        </svg>
      </button>

      {open && (
        <div className="project-menu" role="menu" data-testid="workspace-menu">
          <div className="project-menu-label">Workspace</div>

          {active && (
            <div className="pmi-current">
              <div className="pmi-top">
                <span className="pmi-name">{active.name}</span>
                <span className="pmi-branch">{branch ?? '无 Git'}</span>
              </div>
              <div className="pmi-path mono">{active.path}</div>
            </div>
          )}

          {recent.length > 0 && (
            <>
              <div className="project-menu-label">Recent</div>
              {recent.map(p => (
                <button
                  key={p.path}
                  className={`project-menu-item ${active && p.path === active.path ? 'active' : ''}`}
                  onClick={() => { onSelect?.(p); setOpen(false) }}
                >
                  <div className="pmi-top">
                    <span className="pmi-name">{p.name}</span>
                    <span className="pmi-branch">
                      {p.git ? (p.git.dirty ? `*${p.git.branch}` : p.git.branch) : '无 Git'}
                    </span>
                  </div>
                  <div className="pmi-path mono">{p.path}</div>
                </button>
              ))}
            </>
          )}

          <div className="project-menu-divider" />
          <button
            className="project-menu-item open-folder"
            data-testid="workspace-open-folder"
            onClick={() => { onOpenFolder?.(); setOpen(false) }}
          >
            <span>Open Folder…</span>
          </button>
          <button
            className="project-menu-item use-default"
            data-testid="workspace-use-default"
            onClick={() => { onUseDefault?.(); setOpen(false) }}
          >
            <span>Use Default Workspace</span>
          </button>
        </div>
      )}
    </div>
  )
}
