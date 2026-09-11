/**
 * eventAdapter — 把 daemon 推送的事件翻译成 renderer 认识的 MockEvent。
 *
 * 这是 D2 与 D3 的接缝：UI / store 只认 MockEvent，runStore.applyEvent 负责折叠。
 * daemon 事件命名与 bus/events.py 对齐；这里只挑出有 UI 含义的事件，
 * 其余（step.*, llm.usage, log.line, session.* 元数据, subagent.* 等）返回 null 丢弃。
 */
import type { DaemonEvent } from './types'
import type { MockEvent } from '../renderer/mocks/mockEvents'
import type { PermissionRequest, ToolCall } from '../renderer/mocks/types'

/** 从工具参数里挑一个最有代表性的「目标」用于 ToolCard 展示。 */
function deriveTarget(params: Record<string, unknown> | undefined): string {
  if (!params) return ''
  return (
    (params.command as string) ??
    (params.path as string) ??
    (params.file_path as string) ??
    (params.pattern as string) ??
    (params.target as string) ??
    ''
  )
}

/** 工具参数拍平成字符串表，供 ToolCard 的 args 区展示。 */
function deriveArgs(params: Record<string, unknown> | undefined): Record<string, string> {
  const out: Record<string, string> = {}
  if (!params) return out
  for (const [k, v] of Object.entries(params)) {
    out[k] = typeof v === 'string' ? v : JSON.stringify(v)
  }
  return out
}

/** 把 daemon 的 permission 决策字符串归一化成 MockEvent 的 allowed/denied。 */
function normalizeDecision(decision: string): 'allowed' | 'denied' {
  return decision.includes('allow') ? 'allowed' : 'denied'
}

export function toMockEvent(e: DaemonEvent): MockEvent | null {
  switch (e.type) {
    case 'run.started':
      // goal 即用户本次的目标/首条消息
      return { type: 'run.started', content: e.goal }

    case 'tool.call_started': {
      const tool: ToolCall = {
        id: e.tool_use_id,
        name: e.tool_name,
        state: 'running',
        target: deriveTarget(e.params as Record<string, unknown>),
        args: deriveArgs(e.params as Record<string, unknown>),
      }
      return { type: 'tool.started', tool }
    }

    case 'tool.call_finished':
      return {
        type: 'tool.finished',
        id: e.tool_use_id,
        durationMs: e.elapsed_ms,
        result: e.output,
      }

    case 'tool.call_failed':
      return {
        type: 'tool.failed',
        id: e.tool_use_id,
        durationMs: e.elapsed_ms,
        error: e.error_message,
      }

    case 'permission.requested': {
      const request: PermissionRequest = {
        tool: e.tool_name,
        target: e.param_preview || deriveTarget(e.params as Record<string, unknown>),
        reason: e.param_preview || '需要你的授权才能执行',
        // 透传 daemon 的 tool_use_id，供 PermissionCard 回传 permission.respond（D3.7 闭环）
        id: e.tool_use_id,
      }
      return { type: 'permission.requested', request }
    }

    case 'permission.granted':
    case 'permission.denied':
      return { type: 'permission.resolved', decision: normalizeDecision(e.decision) }

    case 'run.finished':
      return e.status === 'success'
        ? { type: 'run.completed' }
        : { type: 'run.failed', reason: e.reason ?? '运行失败' }

    case 'llm.token':
      // 增量 token，runStore 会追加到最后一条 assistant 消息
      return { type: 'assistant.token', token: e.token }

    // 以下事件当前没有独立 UI 含义，丢弃（不阻断后续事件）
    // 其中 agent.activity（活动状态层）与 agent.observer（行为观测层）是新增的旁路事件，
    // 本阶段仅做契约镜像，渲染留到下一阶段（避免本阶段改动 Desktop UI 布局）。
    default:
      return null
  }
}

/** 批量转换；过滤掉无意义的事件。 */
export function toMockEvents(events: DaemonEvent[]): MockEvent[] {
  const out: MockEvent[] = []
  for (const e of events) {
    const m = toMockEvent(e)
    if (m) out.push(m)
  }
  return out
}
