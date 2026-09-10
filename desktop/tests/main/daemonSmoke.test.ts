// @vitest-environment node
/**
 * 真实 daemon smoke（D3.8）。
 *
 * 默认跳过；仅当环境变量 RUN_DAEMON_SMOKE=1 且有一个 kama-core 监听在
 * 127.0.0.1:<KAMA_SMOKE_PORT|7437> 时才运行。目的是用「真·TS 模块」
 * （KamaClient + DaemonRpc + eventAdapter）端到端验证：
 *   ping → subscribe → agent.run → 收到 run.started / assistant.token / run.finished 事件流。
 *
 * 不在普通 `npm test` 里跑，避免对运行中的 daemon 产生依赖。
 */
import { describe, it, expect, beforeAll } from 'vitest'
import { KamaClient } from '../../src/main/kamaClient'
import { DaemonRpc } from '../../src/main/daemonRpc'

const HOST = '127.0.0.1'
const PORT = Number(process.env.KAMA_SMOKE_PORT || 7437)

describe.skipIf(!process.env.RUN_DAEMON_SMOKE)('真实 daemon 端到端 smoke', () => {
  let rpc: DaemonRpc
  let client: KamaClient

  beforeAll(async () => {
    client = new KamaClient(HOST, PORT, { autoReconnect: false })
    rpc = new DaemonRpc(client)
    await client.connect()
  })

  it('core.ping 返回版本号', async () => {
    const pong = await rpc.ping()
    expect(typeof pong.server_version).toBe('string')
    expect(pong.server_version.length).toBeGreaterThan(0)
  })

  it('agent.run 产生 run.started → assistant.token/run.finished 事件流', async () => {
    const seen: string[] = []
    rpc.onMockEvent((e) => seen.push(e.type))

    await rpc.subscribe(['*'], 'global', null)
    const { run_id } = await rpc.runAgent('用一句话介绍你自己')

    // 等待 run 结束（成功或失败都算事件链路打通）
    const deadline = Date.now() + 120_000
    while (!seen.includes('run.completed') && !seen.includes('run.failed') && Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 500))
    }

    expect(run_id).toBeTruthy()
    expect(seen).toContain('run.started')
    // 至少收到一条「流式 token」或「结束」事件，证明事件流真的从 daemon 推过来了
    expect(seen.some((t) => t === 'assistant.token' || t === 'run.completed' || t === 'run.failed')).toBe(true)

    await client.close()
  }, 150_000)
})
