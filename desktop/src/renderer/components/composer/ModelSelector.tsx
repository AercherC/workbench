import { useEffect, useRef } from 'react'
import type { ModelOption } from '../../mocks/types'
import './ModelSelector.css'

interface ModelSelectorProps {
  currentModel: string
  models: ModelOption[]
  disabled?: boolean
  open: boolean
  onOpenChange: (open: boolean) => void
  onSelect: (modelId: string) => void
  onAfterSelect?: () => void
  /** D5：菜单底部「新增 API 配置」入口 → 打开设置面板 */
  onAddApi?: () => void
}

/**
 * 模型选择器 — D2 只做 UI state，选择后仅更新前端显示。
 * 圆点统一用中性色（DESIGN.md：不引入品牌色，不用装饰性彩色点）。
 * D5：菜单底部提供「新增 API 配置」，新增后立刻出现在这个列表里。
 */
export function ModelSelector({
  currentModel, models, disabled = false, open, onOpenChange, onSelect, onAfterSelect, onAddApi
}: ModelSelectorProps) {
  const ref = useRef<HTMLDivElement>(null)
  const current = models.find(m => m.id === currentModel)

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onOpenChange(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open, onOpenChange])

  return (
    <div className="composer-model-wrap" ref={ref}>
      <button
        className={`composer-model ${open ? 'open' : ''}`}
        onClick={() => onOpenChange(!open)}
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={open}
        data-testid="model-trigger"
      >
        <span className="model-brand" aria-hidden="true" />
        <span className="model-name">{current?.name ?? currentModel}</span>
        <svg width="8" height="8" viewBox="0 0 8 8" fill="none"
             style={{ transform: open ? 'rotate(180deg)' : 'none', transition: 'transform 120ms' }}>
          <path d="M1.5 3l2.5 2.5L6.5 3" stroke="currentColor" strokeWidth="1"
                strokeLinecap="round" strokeLinejoin="round"/>
        </svg>
      </button>

      {open && (
        <div className="composer-model-menu" role="listbox" data-testid="model-menu">
          <div className="model-menu-label">选择模型</div>
          {models.map(m => (
            <button
              key={m.id}
              role="option"
              aria-selected={m.id === currentModel}
              className={`model-menu-item ${m.id === currentModel ? 'active' : ''}`}
              onClick={() => {
                onSelect(m.id)
                onOpenChange(false)
                onAfterSelect?.()
              }}
            >
              <span className="model-brand" aria-hidden="true" />
              <div className="model-menu-info">
                <span className="model-menu-name">{m.name}</span>
                <span className="model-menu-provider">{m.provider}</span>
              </div>
              {m.id === currentModel && (
                <svg width="12" height="12" viewBox="0 0 12 12" fill="none">
                  <path d="M2 6l3 3 5-5" stroke="currentColor" strokeWidth="1.4"
                        strokeLinecap="round" strokeLinejoin="round"/>
                </svg>
              )}
            </button>
          ))}

          {/* 新增 API 配置入口（D5） */}
          {onAddApi && (
            <button
              className="model-menu-add"
              data-testid="model-add-api"
              onClick={() => {
                onOpenChange(false)
                onAddApi()
              }}
            >
              ＋ 新增 API 配置
            </button>
          )}
        </div>
      )}
    </div>
  )
}
