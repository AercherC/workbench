/**
 * DaemonManager — 负责 kama-core 的生命周期：探测 → 必要时 spawn → 健康探活。
 *
 * 用法（main 进程）：
 *   const dm = new DaemonManager({ host, port, command: 'python', args: ['-m','kama_claude.core.app'], cwd: REPO_ROOT })
 *   await dm.start()              // 已有则复用，没有则拉起
 *   const client = dm.getClient() // 已连好的 KamaClient，交给 IPC handler 使用
 *
 * 探测逻辑：daemon 不主动广播 core.started（见 src/kama_claude/core/app.py），
 * 因此以 core.ping 成功作为就绪判据。
 */

import { spawn } from 'node:child_process'
import type { ChildProcess } from 'node:child_process'
import { EventEmitter } from 'node:events'
import { KamaClient } from './kamaClient'

export type DaemonStatus = 'down' | 'starting' | 'ready' | 'error'

export interface DaemonManagerOptions {
  host: string
  port: number
  /** Python 解释器或 uv 启动器；默认 'python'。 */
  command: string
  /** daemon 入口参数；默认 ['-m', 'kama_claude.core.app']。 */
  args?: string[]
  /** 项目根目录（spawn 的 cwd）。 */
  cwd: string
  /** 注入给 daemon 进程的额外环境变量。 */
  env?: Record<string, string>
  /** 探活总超时（ms），默认 15000。 */
  probeTimeoutMs?: number
  /** 探活轮询间隔（ms），默认 250。 */
  probeIntervalMs?: number
  /** 注入客户端工厂（测试用）；默认 new KamaClient(..., { autoReconnect:false })。 */
  clientFactory?: () => KamaClient
  /** 注入 spawn 实现（测试用）；默认 node:child_process spawn。 */
  spawnImpl?: (cmd: string, args: string[], opts: SpawnOptions) => ChildProcess
}

interface SpawnOptions {
  cwd: string
  env: NodeJS.ProcessEnv
  stdio: ['ignore', 'pipe', 'pipe']
}

export class DaemonManager extends EventEmitter {
  private readonly opts: Required<Pick<DaemonManagerOptions, 'host' | 'port'>> &
    DaemonManagerOptions
  private readonly client: KamaClient
  private child: ChildProcess | null = null
  private status: DaemonStatus = 'down'
  private probeTimer: NodeJS.Timeout | null = null
  private logLines: string[] = []

  constructor(options: DaemonManagerOptions) {
    super()
    this.opts = options
    const factory =
      options.clientFactory ??
      (() => new KamaClient(options.host, options.port, { autoReconnect: false }))
    this.client = factory()
  }

  // ---- 公共 API ----

  /** 启动：先探测既有 daemon，没有则 spawn 并轮询至 ready。 */
  async start(): Promise<void> {
    if (await this.probeOnce()) {
      this.setStatus('ready')
      return
    }
    this.spawnChild()
    this.setStatus('starting')
    await this.waitUntilReady()
  }

  /** 当前 daemon 就绪状态。 */
  getStatus(): DaemonStatus {
    return this.status
  }

  /** 已连好的 KamaClient（探针与业务共用同一连接）。 */
  getClient(): KamaClient {
    return this.client
  }

  /** daemon 子进程的标准错误日志（调试用）。 */
  getLog(): string[] {
    return this.logLines
  }

  /** 关闭：优先温和终止子进程，再断开客户端。 */
  async stop(): Promise<void> {
    if (this.probeTimer) {
      clearTimeout(this.probeTimer)
      this.probeTimer = null
    }
    if (this.child) {
      this.child.kill('SIGTERM')
      this.child = null
    }
    await this.client.close().catch(() => undefined)
    this.setStatus('down')
  }

  /**
   * 运行时更新 spawn 配置（命令/参数/cwd）。
   * 用于 D5.1 用户在设置里改了项目根/Python 路径后，立刻用新配置重启 daemon。
   * 注意：只改 opts 不杀进程，调用方负责后续 stop / restart。
   */
  setSpawn(opts: { command?: string; args?: string[]; cwd?: string; env?: Record<string, string> }): void {
    if (opts.command !== undefined) this.opts.command = opts.command
    if (opts.args !== undefined) this.opts.args = opts.args
    if (opts.cwd !== undefined) this.opts.cwd = opts.cwd
    if (opts.env !== undefined) this.opts.env = { ...(this.opts.env ?? {}), ...opts.env }
  }

  // ---- 内部 ----

  private setStatus(s: DaemonStatus) {
    if (this.status === s) return
    this.status = s
    this.emit('status', s)
  }

  private spawnChild() {
    const args = this.opts.args ?? ['-m', 'kama_claude.core.app']
    const env: NodeJS.ProcessEnv = {
      ...process.env,
      ...(this.opts.env ?? {}),
      KAMA_HOST: this.opts.host,
      KAMA_PORT: String(this.opts.port),
    }
    const spawnImpl =
      this.opts.spawnImpl ??
      ((cmd: string, a: string[], o: SpawnOptions) => spawn(cmd, a, o))
    this.logLines = []
    this.child = spawnImpl(this.opts.command, args, {
      cwd: this.opts.cwd,
      env,
      stdio: ['ignore', 'pipe', 'pipe'],
    })
    this.child.stdout?.on('data', (d: Buffer) => {
      for (const line of d.toString('utf8').split('\n')) {
        if (line) this.logLines.push(line)
      }
    })
    this.child.stderr?.on('data', (d: Buffer) => {
      for (const line of d.toString('utf8').split('\n')) {
        if (line) this.logLines.push(line)
      }
    })
    this.child.on('exit', (code) => {
      // 仍在 starting 却提前退出：spawn 失败（端口冲突 / 解释器缺失等）
      if (this.status === 'starting') {
        this.setStatus('error')
        this.emit('spawn-error', new Error(`daemon exited early with code ${code}`))
      }
    })
  }

  /** 单次探测：连上并 core.ping 成功返回 true。 */
  private async probeOnce(): Promise<boolean> {
    try {
      await this.client.connect()
      await this.client.sendCommand('core.ping', { client: 'kamaclaude-desktop' })
      return true
    } catch {
      return false
    }
  }

  private waitUntilReady(): Promise<void> {
    const timeout = this.opts.probeTimeoutMs ?? 15_000
    const interval = this.opts.probeIntervalMs ?? 250
    const deadline = Date.now() + timeout
    return new Promise<void>((resolve, reject) => {
      const tick = async () => {
        if (this.status === 'ready') {
          resolve()
          return
        }
        if (this.status === 'error') {
          reject(new Error('daemon spawn failed'))
          return
        }
        if (await this.probeOnce()) {
          this.setStatus('ready')
          resolve()
          return
        }
        if (Date.now() >= deadline) {
          reject(new Error(`daemon not ready within ${timeout}ms`))
          return
        }
        this.probeTimer = setTimeout(() => void tick(), interval)
      }
      void tick()
    })
  }
}
