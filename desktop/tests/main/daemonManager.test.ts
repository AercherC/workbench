// @vitest-environment node

import { describe, it, expect, afterEach, vi } from 'vitest'
import { createServer, AddressInfo } from 'node:net'
import { spawn } from 'node:child_process'
import type { ChildProcess } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'
import { DaemonManager } from '../../src/main/daemonManager'

const __dirname = dirname(fileURLToPath(import.meta.url))
const FIXTURE = join(__dirname, 'fixtures', 'fakeDaemon.cjs')

/** 借一个空闲端口（存在极小竞态，测试场景可接受）。 */
function getFreePort(): Promise<number> {
  return new Promise((resolve) => {
    const s = createServer()
    s.listen(0, '127.0.0.1', () => {
      const port = (s.address() as AddressInfo).port
      s.close(() => resolve(port))
    })
  })
}

/** 预起一个假 daemon，返回子进程与端口。 */
function startFakeDaemon(port: number): Promise<ChildProcess> {
  return new Promise((resolve, reject) => {
    const child = spawn('node', [FIXTURE, String(port)], { stdio: ['ignore', 'pipe', 'pipe'] })
    const onData = (d: Buffer) => {
      if (d.toString('utf8').includes('FAKE_DAEMON_LISTENING')) {
        child.stdout?.off('data', onData)
        resolve(child)
      }
    }
    child.stdout?.on('data', onData)
    child.on('error', reject)
    child.on('exit', (code) => {
      if (code !== 0 && code !== null) reject(new Error(`fake daemon exited ${code}`))
    })
  })
}

describe('DaemonManager', () => {
  const extras: ChildProcess[] = []

  afterEach(async () => {
    for (const c of extras) c.kill('SIGTERM')
    extras.length = 0
    vi.restoreAllMocks()
  })

  it('已有 daemon 时复用而非 spawn（child 为 null）', async () => {
    const port = await getFreePort()
    const fake = await startFakeDaemon(port)
    extras.push(fake)

    const dm = new DaemonManager({
      host: '127.0.0.1',
      port,
      command: 'node',
      args: [FIXTURE, String(port)],
      cwd: __dirname,
    })
    await dm.start()
    expect(dm.getStatus()).toBe('ready')
    expect(dm.getClient().getState()).toBe('connected')
    // 探针复用了既有连接，未 spawn 子进程
    expect((dm as any).child).toBeNull()
    // 业务侧可继续用同一个 client 发命令
    const pong = await dm.getClient().sendCommand('core.ping', { client: 't' })
    expect(pong.server_version).toBe('0.0.0-fake')
    await dm.stop()
  })

  it('没有 daemon 时 spawn 并轮询至 ready', async () => {
    const port = await getFreePort()
    const dm = new DaemonManager({
      host: '127.0.0.1',
      port,
      command: 'node',
      args: [FIXTURE, String(port)],
      cwd: __dirname,
      probeTimeoutMs: 5000,
      probeIntervalMs: 100,
    })
    await dm.start()
    expect(dm.getStatus()).toBe('ready')
    expect((dm as any).child).not.toBeNull()
    const pong = await dm.getClient().sendCommand('core.ping', { client: 't' })
    expect(pong.server_version).toBe('0.0.0-fake')
    await dm.stop()
    expect(dm.getStatus()).toBe('down')
  })

  it('spawn 失败（进程立即退出）则 start 拒绝且状态 error', async () => {
    const port = await getFreePort()
    const dm = new DaemonManager({
      host: '127.0.0.1',
      port,
      command: 'node',
      args: ['-e', 'process.exit(1)'],
      cwd: __dirname,
      probeTimeoutMs: 1500,
      probeIntervalMs: 120,
    })
    await expect(dm.start()).rejects.toThrow()
    expect(dm.getStatus()).toBe('error')
  })

  it('通过注入的 clientFactory 验证探活只发 core.ping', async () => {
    const port = await getFreePort()
    const sent: string[] = []
    const dm = new DaemonManager({
      host: '127.0.0.1',
      port,
      command: 'node',
      args: [FIXTURE, String(port)],
      cwd: __dirname,
      probeTimeoutMs: 5000,
      probeIntervalMs: 100,
      clientFactory: () => {
        const fake: any = {
          connect: vi.fn().mockResolvedValue(undefined),
          sendCommand: vi.fn(async (method: string) => {
            sent.push(method)
            return { server_version: 'x', uptime_ms: 0, received_at: '' }
          }),
          close: vi.fn().mockResolvedValue(undefined),
          getState: () => 'connected',
          on: vi.fn(),
        }
        return fake
      },
    })
    await dm.start()
    expect(sent).toContain('core.ping')
    await dm.stop()
  })
})
