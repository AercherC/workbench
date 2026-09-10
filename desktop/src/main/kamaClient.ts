/**
 * KamaClient — Desktop ↔ kama-core TCP 客户端。
 *
 * 协议：JSON-RPC 2.0 over NDJSON（每帧以 \n 结束，单帧上限 64 MB）。
 * 镜像 src/kama_claude/core/transport/socket_client.py 的语义，但跑在 Node 里。
 *
 * 不暴露给 renderer —— 由 main 进程的 IPC handler 调用，再通过 webContents.send 转发。
 */

import { Socket } from 'node:net'
import { EventEmitter } from 'node:events'

const MAX_LINE_BYTES = 64 * 1024 * 1024 // 64 MB；与 daemon 一致
const RECONNECT_BASE_MS = 1000
const RECONNECT_MAX_MS = 30_000

export type KamaClientState = 'disconnected' | 'connecting' | 'connected' | 'error'

export interface KamaClientOptions {
  /** 是否在断线后自动重连（默认 true）。 */
  autoReconnect?: boolean
  /** 重连最大退避（默认 30s）。 */
  autoReconnectMaxMs?: number
}

export class IpcError extends Error {
  readonly code: number
  constructor(code: number, message: string) {
    super(`[${code}] ${message}`)
    this.name = 'IpcError'
    this.code = code
  }
}

type Pending = {
  resolve: (value: any) => void
  reject: (reason: Error) => void
}

/**
 * TCP 客户端，负责 JSON-RPC 命令发送与服务端推送事件分发。
 * 单一连接、单一读循环；connect() 幂等，已连接时立即返回。
 */
export class KamaClient extends EventEmitter {
  private readonly host: string
  private readonly port: number
  private readonly autoReconnect: boolean
  private readonly reconnectMaxMs: number

  private socket: Socket | null = null
  /** 当前未终结帧的待拼接 chunk 列表（仅在出现 \n 时才拼接，避免大帧 O(n²) 内存抖动）。 */
  private frameChunks: Buffer[] = []
  private frameBytes = 0
  private state: KamaClientState = 'disconnected'
  private pending = new Map<string, Pending>()
  private nextId = 0
  private reconnectAttempt = 0
  private reconnectTimer: NodeJS.Timeout | null = null
  private closed = false

  constructor(host: string, port: number, opts: KamaClientOptions = {}) {
    super()
    this.host = host
    this.port = port
    this.autoReconnect = opts.autoReconnect ?? true
    this.reconnectMaxMs = opts.autoReconnectMaxMs ?? RECONNECT_MAX_MS
  }

  // ---- 公共 API ----

  /** 当前连接状态。 */
  getState(): KamaClientState {
    return this.state
  }

  /**
  建立 TCP 连接。幂等：若已 connected 立即 resolve；若正在 connecting 复用同一个 Promise。
  失败时根据 autoReconnect 决定是否自动重连。
  */
  connect(): Promise<void> {
    if (this.state === 'connected') return Promise.resolve()
    if (this.connectingPromise) return this.connectingPromise

    this.closed = false
    this.frameChunks = []
    this.frameBytes = 0
    this.setState('connecting')
    this.connectingPromise = new Promise<void>((resolve, reject) => {
      const sock = new Socket()
      this.socket = sock

      const onConnect = () => {
        sock.removeListener('error', onError)
        this.reconnectAttempt = 0
        this.setState('connected')
        this.connectingPromise = null
        resolve()
      }
      const onError = (err: Error) => {
        sock.removeListener('connect', onConnect)
        this.setState('error')
        sock.destroy()
        this.socket = null
        this.connectingPromise = null
        reject(err)
      }

      sock.once('connect', onConnect)
      sock.once('error', onError)
      sock.setNoDelay(true)
      sock.connect(this.port, this.host)

      sock.on('data', (chunk) => this.onData(chunk))
      sock.on('close', () => this.onSocketClose())
      sock.on('error', (err) => {
        // 运行期 error：仅 emit，不 reject（已 settled 的 pending 已在 close 里清理）
        this.emit('socket-error', err)
      })
    })

    return this.connectingPromise
  }

  private connectingPromise: Promise<void> | null = null

  /** 主动断开，不再重连。 */
  async close(): Promise<void> {
    this.closed = true
    this.frameChunks = []
    this.frameBytes = 0
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer)
      this.reconnectTimer = null
    }
    if (this.socket) {
      this.socket.end()
      this.socket.destroy()
      this.socket = null
    }
    this.setState('disconnected')
    this.rejectAllPending(new Error('client closed'))
  }

  /**
  发送 JSON-RPC 命令，等待响应。
  未连接时抛错；运行时断线会 reject 该 pending。
  */
  sendCommand(method: string, params: Record<string, unknown>): Promise<any> {
    if (this.state !== 'connected' || !this.socket) {
      return Promise.reject(new Error('not connected'))
    }
    const id = this.makeId()
    const request = { jsonrpc: '2.0', id, method, params }
    return new Promise<any>((resolve, reject) => {
      this.pending.set(id, { resolve, reject })
      const line = JSON.stringify(request) + '\n'
      this.socket!.write(line, 'utf8', (err) => {
        if (err) {
          this.pending.delete(id)
          reject(err)
        }
      })
    })
  }

  // ---- 内部 ----

  private setState(s: KamaClientState) {
    if (this.state === s) return
    this.state = s
    this.emit('state', s)
  }

  private makeId(): string {
    // 单连接内递增；daemon 不依赖全局唯一性，只用来匹配响应
    this.nextId += 1
    return `u-${this.nextId}`
  }

  private onData(chunk: Buffer) {
    this.frameChunks.push(chunk)
    this.frameBytes += chunk.length
    // 单帧超过上限：按 daemon 语义直接丢弃，不拼接、不解析（避免大帧内存抖动）
    if (this.frameBytes > MAX_LINE_BYTES) {
      this.frameChunks = []
      this.frameBytes = 0
      this.emit('protocol-warning', `line exceeded ${MAX_LINE_BYTES} bytes, dropped`)
      return
    }
    this.scanFrames()
  }

  /**
   * 在 frameChunks 末尾（最新 chunk）找 \n。
   * 换行符是单字节，不会跨 chunk 边界，故只需扫描最新 chunk；
   * 找到后把「此前所有 chunk + 最新 chunk[0..nl]」拼成一行，余下部分成为新帧头。
   */
  private scanFrames() {
    while (this.frameChunks.length > 0) {
      const last = this.frameChunks[this.frameChunks.length - 1]
      const nl = last.indexOf(0x0a)
      if (nl === -1) break // 本 chunk 无换行，等更多数据
      const line = this.buildLine(nl)
      const rest = last.subarray(nl + 1)
      this.frameChunks = rest.length > 0 ? [rest] : []
      this.frameBytes = rest.length
      if (line.length > 0) this.dispatchLine(line)
    }
  }

  private buildLine(nl: number): Buffer {
    if (this.frameChunks.length === 1) return this.frameChunks[0].subarray(0, nl)
    const head = this.frameChunks.slice(0, -1)
    head.push(this.frameChunks[this.frameChunks.length - 1].subarray(0, nl))
    return Buffer.concat(head)
  }

  private dispatchLine(line: Buffer) {
    let msg: any
    try {
      msg = JSON.parse(line.toString('utf8'))
    } catch {
      this.emit('protocol-warning', 'invalid JSON line')
      return
    }

    if (msg && msg.jsonrpc === '2.0' && msg.id != null) {
      // RPC 响应
      const p = this.pending.get(msg.id)
      if (!p) return
      this.pending.delete(msg.id)
      if (msg.error) {
        const code = typeof msg.error.code === 'number' ? msg.error.code : -32603
        const message = msg.error.message ?? 'unknown error'
        p.reject(new IpcError(code, message))
      } else {
        p.resolve(msg.result ?? null)
      }
      return
    }

    if (msg && msg.kind === 'event' && msg.event) {
      this.emit('event', msg.event)
      return
    }

    this.emit('protocol-warning', 'unknown message shape')
  }

  private rejectAllPending(err: Error) {
    for (const p of this.pending.values()) p.reject(err)
    this.pending.clear()
  }

  private onSocketClose() {
    const wasConnected = this.state === 'connected'
    this.socket = null
    this.rejectAllPending(new Error('socket closed'))
    if (this.closed) {
      this.setState('disconnected')
      return
    }
    if (!this.autoReconnect) {
      this.setState('disconnected')
      return
    }
    this.scheduleReconnect(wasConnected)
  }

  private scheduleReconnect(wasConnected: boolean) {
    this.reconnectAttempt += 1
    const delay = Math.min(
      RECONNECT_BASE_MS * 2 ** (this.reconnectAttempt - 1),
      this.reconnectMaxMs
    )
    this.setState(wasConnected ? 'error' : 'disconnected')
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null
      this.connect().catch(() => { /* swallow；onSocketClose 会再触发重连 */ })
    }, delay)
  }
}