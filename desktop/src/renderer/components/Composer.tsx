import { useState, useRef, useEffect } from 'react'
import type { ModelOption, RunState, ContextChipData } from '../mocks/types'
import { isBusy } from '../stores/runStore'
import { ContextChip } from './composer/ContextChip'
import { ModelSelector } from './composer/ModelSelector'
import { SendStopButton } from './composer/SendStopButton'
import './Composer.css'

const MAX_TEXTAREA_HEIGHT = 200

interface ComposerProps {
  currentModel: string
  models: ModelOption[]
  runState?: RunState
  disabled?: boolean
  contextChips?: ContextChipData[]
  onModelChange?: (modelId: string) => void
  onSend?: (content: string) => void
  onStop?: () => void
  onAddChip?: () => void
  onRemoveChip?: (id: string) => void
  /** D5：模型菜单里的「新增 API 配置」入口 */
  onAddApi?: () => void
}

// Composer — 居中白卡片，发送/停止按钮内嵌右下
export function Composer({
  currentModel, models, runState = 'idle', disabled = false,
  contextChips = [], onModelChange, onSend, onStop, onAddChip, onRemoveChip, onAddApi
}: ComposerProps) {
  const [value, setValue] = useState('')
  const [focused, setFocused] = useState(false)
  const [modelMenuOpen, setModelMenuOpen] = useState(false)
  const textareaRef = useRef<HTMLTextAreaElement>(null)

  const running = isBusy(runState)

  useEffect(() => {
    if (!running && !disabled) textareaRef.current?.focus()
  }, [running, disabled])

  const autoGrow = (el: HTMLTextAreaElement) => {
    el.style.height = 'auto'
    el.style.height = Math.min(el.scrollHeight, MAX_TEXTAREA_HEIGHT) + 'px'
  }

  const handleInput = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    setValue(e.target.value)
    autoGrow(e.target)
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      handleSend()
    }
    // Shift+Enter 交给 textarea 默认换行
    if (e.key === 'Escape' && modelMenuOpen) {
      setModelMenuOpen(false)
    }
  }

  const handleSend = () => {
    const v = value.trim()
    if (!v || running || disabled) return
    onSend?.(v)
    setValue('')
    if (textareaRef.current) textareaRef.current.style.height = 'auto'
  }

  const canSend = value.trim().length > 0 && !running && !disabled

  return (
    <div className={`composer ${focused ? 'focused' : ''} ${disabled ? 'disabled' : ''}`}>
      {/* Context chips 行 */}
      {contextChips.length > 0 && (
        <div className="composer-chips">
          {contextChips.map(c => (
            <ContextChip key={c.id} chip={c} onRemove={(id) => onRemoveChip?.(id)} />
          ))}
        </div>
      )}

      <textarea
        ref={textareaRef}
        className="composer-input"
        placeholder={disabled ? 'Agent 服务未启动' : '随便问点什么，/ 可查看命令，@ 可添加上下文…'}
        value={value}
        onChange={handleInput}
        onKeyDown={handleKeyDown}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        disabled={disabled}
        rows={1}
        data-testid="composer-input"
        aria-label="输入任务"
      />

      <div className="composer-bottom">
        <div className="composer-left">
          <button
            className="composer-plus"
            onClick={() => onAddChip?.()}
            disabled={disabled}
            aria-label="添加上下文"
            title="添加上下文"
            data-testid="add-chip"
          >
            <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
              <path d="M7 2v10M2 7h10" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round"/>
            </svg>
          </button>

          <ModelSelector
            currentModel={currentModel}
            models={models}
            disabled={disabled}
            open={modelMenuOpen}
            onOpenChange={setModelMenuOpen}
            onSelect={(id) => onModelChange?.(id)}
            onAfterSelect={() => textareaRef.current?.focus()}
            onAddApi={onAddApi}
          />
        </div>

        <SendStopButton
          running={running}
          canSend={canSend}
          onSend={handleSend}
          onStop={() => onStop?.()}
        />
      </div>
    </div>
  )
}
