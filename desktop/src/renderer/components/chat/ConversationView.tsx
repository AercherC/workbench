import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { SessionState } from '../../mocks/types'
import { AgentRunBlock } from './AgentRunBlock'
import { PermissionCard } from './PermissionCard'
import { ErrorNotice } from './ErrorNotice'
import './chat.css'

/** 首屏最多渲染多少条（长历史一次挂载上千节点会卡死，先只渲染最近的一屏） */
const INITIAL_VISIBLE = 40
/** 每次「显示更早」追加的条数 */
const PAGE_SIZE = 40
/** 距底部多少 px 内视为「贴底」，新内容到达时自动跟随 */
const STICK_THRESHOLD = 80

interface ConversationViewProps {
  session: SessionState
  onAllowPermission: () => void
  onDenyPermission: () => void
  onRetry?: () => void
}

/**
 * 会话视图 — 按 timeline 顺序渲染，末尾追加权限卡 / 失败提示。
 * 消息左对齐、最大宽度 720px（DESIGN.md §3.3）。
 *
 * 长历史处理（D5）：
 *  - 默认只渲染最近 INITIAL_VISIBLE 条，其余折叠为顶部「显示更早的消息」按钮，避免一次性
 *    挂载大量 DOM 造成卡死；配合 CSS content-visibility 让视口外消息不参与布局/绘制。
 *  - 打开会话 / 流式输出时自动贴底；用户手动向上翻阅后不再强制跟随。
 */
export function ConversationView({
  session,
  onAllowPermission,
  onDenyPermission,
  onRetry
}: ConversationViewProps) {
  const scrollRef = useRef<HTMLDivElement>(null)
  const stickRef = useRef(true)
  const [visibleCount, setVisibleCount] = useState(INITIAL_VISIBLE)

  const items = session.timeline
  const total = items.length
  const hiddenCount = Math.max(0, total - visibleCount)
  const shownItems = hiddenCount > 0 ? items.slice(hiddenCount) : items
  const hasContent = total > 0

  // 切换会话：重置折叠窗口并强制回到最新位置
  useEffect(() => {
    setVisibleCount(INITIAL_VISIBLE)
    stickRef.current = true
  }, [session.id])

  // 流式 token 追加到最后一条消息时 total 不变，这里用「最后一条内容长度」作为额外信号
  const lastItem = total > 0 ? items[total - 1] : undefined
  const lastLen = lastItem && 'content' in lastItem ? lastItem.content.length : 0

  // 贴底：仅在用户本来就位于底部附近时跟随，避免打断向上翻阅
  useLayoutEffect(() => {
    const el = scrollRef.current
    if (!el || !stickRef.current) return
    el.scrollTop = el.scrollHeight
  }, [session.id, total, lastLen, session.runState, visibleCount])

  const handleScroll = useCallback(() => {
    const el = scrollRef.current
    if (!el) return
    stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < STICK_THRESHOLD
  }, [])

  // 展开更早的消息：保持当前视口位置不跳动
  const showEarlier = useCallback(() => {
    const el = scrollRef.current
    const prevHeight = el?.scrollHeight ?? 0
    const prevTop = el?.scrollTop ?? 0
    stickRef.current = false
    setVisibleCount(c => c + PAGE_SIZE)
    requestAnimationFrame(() => {
      const next = scrollRef.current
      if (!next) return
      next.scrollTop = prevTop + (next.scrollHeight - prevHeight)
    })
  }, [])

  return (
    <div className="conversation" data-testid="conversation" ref={scrollRef} onScroll={handleScroll}>
      <div className="conversation-inner">
        {hiddenCount > 0 && (
          <button
            className="conversation-more"
            data-testid="conversation-more"
            onClick={showEarlier}
          >
            显示更早的 {Math.min(hiddenCount, PAGE_SIZE)} 条消息（共 {hiddenCount} 条）
          </button>
        )}

        <AgentRunBlock items={shownItems} />

        {/* 权限请求 — 必须显式点击，Esc 不会裁决 */}
        {session.runState === 'awaiting_permission' && session.permission && (
          <PermissionCard
            request={session.permission}
            onAllow={onAllowPermission}
            onDeny={onDenyPermission}
          />
        )}

        {/* 失败提示 — 说清发生了什么 + 下一步能做什么 */}
        {session.runState === 'failed' && session.errorMessage && (
          <ErrorNotice message={session.errorMessage} onRetry={onRetry} />
        )}

        {!hasContent && (
          <div className="conversation-placeholder" aria-hidden="true"> </div>
        )}
      </div>
    </div>
  )
}
