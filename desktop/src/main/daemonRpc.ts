/**
 * DaemonRpc — 把 daemon 的 11 个 JSON-RPC 命令包成类型化的 TS 方法。
 *
 * 这是 D3.3 的「命令层」：main/index.ts 的 ipcMain.handle 直接委托这里，
 * renderer 通过 preload 桥调用同名方法。所有方法都只是对 KamaClient.sendCommand 的薄封装。
 */
import type { KamaClient } from './kamaClient'
import type { DaemonEvent } from './types'
import { toMockEvent } from './eventAdapter'
import type { MockEvent } from '../renderer/mocks/mockEvents'
import { resolve } from 'node:path'

export interface PongResult {
  server_version: string
  uptime_ms: number
  received_at: string
}
export interface SubscribeResult {
  subscription_id: string
  replayed_count: number
}
export interface CreateSessionResult {
  session_id: string
  status: string
}
export interface SessionSummary {
  session_id: string
  title: string
  status: string
  updated_at: string
}
export interface ListSessionsResult {
  sessions: SessionSummary[]
}
export interface ResumeSessionResult {
  session_id: string
  status: string
}
export interface SendMessageResult {
  run_id: string
}
export interface GetHistoryResult {
  messages: unknown[]
}
export interface CloseSessionResult {
  status: string
}
export interface PermissionRespondResult {
  ok: boolean
}
export interface CompactResult {
  summary_tokens: number
  saved_tokens: number
}

export class DaemonRpc {
  constructor(private readonly client: KamaClient) {}

  ping(): Promise<PongResult> {
    return this.client.sendCommand('core.ping', { client: 'kamaclaude-desktop' })
  }

  runAgent(goal: string, workspacePath: string | null = null): Promise<{ run_id: string }> {
    return this.client.sendCommand('agent.run', {
      goal,
      // Desktop 是 IPC client；缺省目录在这里解析，绝不让 daemon 猜 process.cwd()
      workspace_path: workspacePath ? resolve(workspacePath) : resolve(process.cwd()),
    })
  }

  subscribe(topics: string[], scope = 'global', replay_from_run: string | null = null): Promise<SubscribeResult> {
    return this.client.sendCommand('event.subscribe', { topics, scope, replay_from_run })
  }

  createSession(mode = 'chat', title = '', workspacePath: string | null = null): Promise<CreateSessionResult> {
    return this.client.sendCommand('session.create', {
      mode,
      title,
      // 与 runAgent 同口径：未选择项目时绑定 Desktop client 当前目录
      workspace_path: workspacePath ? resolve(workspacePath) : resolve(process.cwd()),
    })
  }

  listSessions(): Promise<ListSessionsResult> {
    return this.client.sendCommand('session.list', {})
  }

  resumeSession(session_id: string): Promise<ResumeSessionResult> {
    return this.client.sendCommand('session.resume', { session_id })
  }

  sendMessage(session_id: string, content: string): Promise<SendMessageResult> {
    return this.client.sendCommand('session.send_message', { session_id, content })
  }

  getHistory(session_id: string): Promise<GetHistoryResult> {
    return this.client.sendCommand('session.get_history', { session_id })
  }

  closeSession(session_id: string): Promise<CloseSessionResult> {
    return this.client.sendCommand('session.close', { session_id })
  }

  respondPermission(tool_use_id: string, decision: string): Promise<PermissionRespondResult> {
    return this.client.sendCommand('permission.respond', { tool_use_id, decision })
  }

  compactSession(session_id: string, focus = ''): Promise<CompactResult> {
    return this.client.sendCommand('session.compact', { session_id, focus })
  }

  /** 读取 daemon 生效配置摘要（D4.1）：真实默认模型、provider、key 是否存在（不回传明文） */
  getConfig(): Promise<{ default_model: string; provider: string; api_key_present: boolean; host: string; port: number }> {
    return this.client.sendCommand('config.get', {})
  }

  /** 订阅 daemon 事件，经 eventAdapter 转成 MockEvent 后回调（无 UI 含义的事件被丢弃）。 */
  onMockEvent(cb: (e: MockEvent) => void): void {
    this.client.on('event', (daemonEvent: DaemonEvent) => {
      const m = toMockEvent(daemonEvent)
      if (m) cb(m)
    })
  }
}
