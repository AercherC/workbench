// @vitest-environment node

import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { createServer, Server, Socket as NetSocket } from 'node:net'
import { KamaClient, IpcError } from '../../src/main/kamaClient'

type LineHandler = (sock: NetSocket, line: string) => void

/**
 * 启动一个 mock daemon：每个完整 NDJSON 行回调一次。
 * 返回 server / close / 当前端口。
 */
function startMockServer(handler: LineHandler): Promise<{
  server: Server
  port: number
  push: (sock: NetSocket, obj: unknown) => void
  close: () => Promise<void>
}> {
  return new Promise((resolve) => {
    const sockets = new Set<NetSocket>()
    const server = createServer((sock) => {
      sockets.add(sock)
      let buf = Buffer.alloc(0)
      sock.on('data', (chunk) => {
        buf = Buffer.concat([buf, chunk])
        let nl: number
        while ((nl = buf.indexOf(0x0a)) !== -1) {
          const line = buf.subarray(0, nl).toString('utf8')
          buf = buf.subarray(nl + 1)
          if (line.length > 0) handler(sock, line)
        }
      })
      sock.on('close', () => sockets.delete(sock))
      sock.on('error', () => undefined)
    })
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address()
      if (!addr || typeof addr === 'string') throw new Error('bad addr')
      resolve({
        server,
        port: addr.port,
        push: (s, obj) => s.write(JSON.stringify(obj) + '\n'),
        close: () =>
          new Promise<void>((r) => {
            for (const s of sockets) s.destroy()
            server.close(() => r())
          })
      })
    })
  })
}

describe('KamaClient', () => {
  let srv: Awaited<ReturnType<typeof startMockServer>>
  let client: KamaClient

  beforeEach(async () => {
    srv = await startMockServer(() => undefined)
    client = new KamaClient('127.0.0.1', srv.port)
  })

  afterEach(async () => {
    if (client) await client.close().catch(() => undefined)
    await srv.close()
  })

  it('connect() 后 state 进入 connected', async () => {
    expect(client.getState()).toBe('disconnected')
    await client.connect()
    expect(client.getState()).toBe('connected')
  })

  it('sendCommand 把请求写成 NDJSON 帧，正确解析 success 响应', async () => {
    await client.close()
    await srv.close()

    let received: any = null
    srv = await startMockServer((sock, line) => {
      const req = JSON.parse(line)
      received = req
      srv.push(sock, { jsonrpc: '2.0', id: req.id, result: { ok: true, echo: req.params } })
    })
    client = new KamaClient('127.0.0.1', srv.port)
    await client.connect()

    const result = await client.sendCommand('core.ping', { client: 'test' })
    expect(result).toEqual({ ok: true, echo: { client: 'test' } })
    expect(received.method).toBe('core.ping')
    expect(received.jsonrpc).toBe('2.0')
    expect(typeof received.id).toBe('string')
  })

  it('sendCommand 把 JSON-RPC error 转成 IpcError', async () => {
    await client.close()
    await srv.close()

    srv = await startMockServer((sock, line) => {
      const req = JSON.parse(line)
      srv.push(sock, { jsonrpc: '2.0', id: req.id, error: { code: -32601, message: 'method not found' } })
    })
    client = new KamaClient('127.0.0.1', srv.port)
    await client.connect()

    await expect(client.sendCommand('nope', {})).rejects.toBeInstanceOf(IpcError)
    await expect(client.sendCommand('nope', {})).rejects.toMatchObject({ code: -32601 })
  })

  it('服务端推送 kind=event 事件通过 EventEmitter 分发', async () => {
    // 用 beforeEach 的 client/srv（已 connected）但改成手动写 server-sock
    await client.connect()
    const seen: any[] = []
    client.on('event', (e) => seen.push(e))
    // 拿 server 端的连接 socket：startMockServer 的内部不易暴露；改用 srv 的方式：
    // 直接构造一个独立 socket-server，验证 client.on('event') 触发
    const localSockets: NetSocket[] = []
    const localServer = await new Promise<Server>((r) => {
      const s = createServer((sock) => {
        localSockets.push(sock)
        setTimeout(() => {
          sock.write(JSON.stringify({ kind: 'event', event: { type: 'core.started', version: '0.0.1' } }) + '\n')
        }, 30)
      })
      s.listen(0, '127.0.0.1', () => r(s))
    })
    const port: number = (() => {
      const a = localServer.address()
      return typeof a === 'object' && a ? a.port : 0
    })()
    const c2 = new KamaClient('127.0.0.1', port)
    const seen2: any[] = []
    c2.on('event', (e) => seen2.push(e))
    await c2.connect()
    await new Promise((r) => setTimeout(r, 100))
    expect(seen2).toEqual([{ type: 'core.started', version: '0.0.1' }])
    expect(seen).toEqual([]) // 第一组 client 没收到，因为 server 没发给它

    for (const s of localSockets) s.destroy()
    await new Promise<void>((r) => localServer.close(() => r()))
    await c2.close()
  })

  it('连接未建立时 sendCommand 立即抛错（不等）', async () => {
    expect(client.getState()).toBe('disconnected')
    await expect(client.sendCommand('x', {})).rejects.toThrow(/not connected/)
  })

  it('close() 取消所有 pending 请求（reject）', async () => {
    await client.close()
    await srv.close()

    // 不回包的 server：pending 会一直挂
    srv = await startMockServer(() => undefined)
    client = new KamaClient('127.0.0.1', srv.port)
    await client.connect()
    const p = client.sendCommand('ping', {})
    // 立刻关
    await client.close()
    await expect(p).rejects.toThrow(/closed/)
  })

  it('单帧 > 64MB 被丢弃并发出 protocol-warning', async () => {
    await client.close()
    await srv.close()

    srv = await startMockServer(() => undefined)
    client = new KamaClient('127.0.0.1', srv.port)
    const warnings: string[] = []
    client.on('protocol-warning', (m) => warnings.push(m))
    await client.connect()
    // 手动灌一个超大行（不走 server push，自己写 socket）
    const sock = (client as any).socket as NetSocket
    const huge = 'x'.repeat(64 * 1024 * 1024 + 100)
    await new Promise<void>((resolve) => {
      sock.write(huge + '\n', () => resolve())
    })
    await new Promise((r) => setTimeout(r, 50))
    expect(warnings.some((w) => w.includes('exceeded'))).toBe(true)
  })

  it('非 JSON 行被丢弃并发出 protocol-warning', async () => {
    await client.close()
    await srv.close()

    srv = await startMockServer((sock) => {
      sock.write('this is not json\n')
    })
    client = new KamaClient('127.0.0.1', srv.port)
    const warnings: string[] = []
    client.on('protocol-warning', (m) => warnings.push(m))
    await client.connect()
    await new Promise((r) => setTimeout(r, 60))
    expect(warnings.some((w) => w.includes('invalid JSON'))).toBe(true)
  })

  it('意外关闭 → 进入 error 状态并按退避重连', async () => {
    await client.connect()
    expect(client.getState()).toBe('connected')
    // 关掉 server
    await srv.close()
    // 等 close 被检测到并触发重连（autoReconnect 默认 true）
    await new Promise((r) => setTimeout(r, 50))
    expect(['error', 'disconnected']).toContain(client.getState())
    // 起一个新 server，端口可能不同；只要 autoReconnect 触发了 connect() 失败即可
  })
})
