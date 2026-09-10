// @vitest-environment node

import { describe, it, expect, beforeEach, afterEach } from 'vitest'
import { mkdtempSync, rmSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { ConfigService } from '../../src/main/configService'

/**
 * ConfigService 单测（D5）：新增 / 编辑 / 删除 API 配置的行为契约。
 * 不 import electron，可在 node 环境直接跑；daemon 侧用一个最小 fake RPC。
 */
function fakeRpc(opts: { default_model?: string; provider?: string; api_key_present?: boolean } = {}) {
  return {
    getConfig: async () => ({
      default_model: opts.default_model ?? 'claude-sonnet-4-6',
      provider: opts.provider ?? 'Anthropic',
      api_key_present: opts.api_key_present ?? false,
      host: '127.0.0.1',
      port: 7437,
    }),
  }
}

let dir: string
let svc: ConfigService

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), 'kama-cfg-'))
})

afterEach(() => {
  rmSync(dir, { recursive: true, force: true })
})

function make(opts: Parameters<typeof fakeRpc>[0] = {}) {
  svc = new ConfigService(fakeRpc(opts) as never, dir)
  return svc
}

function readDisk() {
  return JSON.parse(readFileSync(join(dir, 'desktop-config.json'), 'utf8'))
}

describe('ConfigService — 新增 API 配置', () => {
  it('新增带 Key 的模型后出现在配置里且 available=true', async () => {
    make()
    const cfg = await svc.saveModel({
      id: 'gpt-5', label: 'GPT-5', provider: 'OpenAI',
      apiBase: 'https://api.openai.com/v1', apiKey: 'sk-test-key',
    })
    const added = cfg.models.find(m => m.id === 'gpt-5')
    expect(added).toBeDefined()
    expect(added?.available).toBe(true)
    expect(added?.hasKey).toBe(true)
    expect(added?.label).toBe('GPT-5')
  })

  it('只填 API Base（本地网关 / Ollama 场景）也算已配置，不会在首页被过滤掉', async () => {
    make()
    const cfg = await svc.saveModel({
      id: 'qwen-local', label: 'Qwen Local', provider: 'Ollama',
      apiBase: 'http://127.0.0.1:11434/v1',
    })
    expect(cfg.models.find(m => m.id === 'qwen-local')?.available).toBe(true)
  })

  it('daemon 自带默认模型与 Desktop 同名配置不重复', async () => {
    make({ default_model: 'claude-sonnet-4-6', api_key_present: true })
    const cfg = await svc.saveModel({
      id: 'claude-sonnet-4-6', label: 'Sonnet', provider: 'Anthropic', apiKey: 'sk-x',
    })
    expect(cfg.models.filter(m => m.id === 'claude-sonnet-4-6')).toHaveLength(1)
    expect(cfg.models.find(m => m.id === 'claude-sonnet-4-6')?.label).toBe('Sonnet')
  })

  it('getConfig 绝不回传 API Key 明文', async () => {
    make()
    await svc.saveModel({ id: 'gpt-5', label: 'gpt-5', provider: 'OpenAI', apiKey: 'sk-secret-value' })
    const cfg = await svc.getConfig()
    expect(JSON.stringify(cfg)).not.toContain('sk-secret-value')
    expect(JSON.stringify(cfg)).not.toContain('apiKey')
  })
})

describe('ConfigService — 编辑与删除', () => {
  it('编辑时未重新输入 Key，保留原来落盘的 Key', async () => {
    make()
    await svc.saveModel({ id: 'gpt-5', label: 'gpt-5', provider: 'OpenAI', apiKey: 'sk-original' })
    await svc.saveModel({ id: 'gpt-5', label: 'GPT-5 改名', provider: 'OpenAI' }) // 不带 apiKey
    expect(readDisk().models[0].apiKey).toBe('sk-original')
    const cfg = await svc.getConfig()
    expect(cfg.models.find(m => m.id === 'gpt-5')?.label).toBe('GPT-5 改名')
    expect(cfg.models.find(m => m.id === 'gpt-5')?.hasKey).toBe(true)
  })

  it('设为默认后 isDefault 唯一且落在该模型上', async () => {
    make()
    await svc.saveModel({ id: 'a', label: 'A', provider: 'OpenAI', apiKey: 'k1' })
    const cfg = await svc.saveModel({ id: 'b', label: 'B', provider: 'OpenAI', apiKey: 'k2', isDefault: true })
    const defaults = cfg.models.filter(m => m.isDefault)
    expect(defaults).toHaveLength(1)
    expect(defaults[0].id).toBe('b')
  })

  it('删除模型后从列表移除，并清理指向它的默认设置', async () => {
    make()
    await svc.saveModel({ id: 'a', label: 'A', provider: 'OpenAI', apiKey: 'k1' })
    await svc.saveModel({ id: 'b', label: 'B', provider: 'OpenAI', apiKey: 'k2', isDefault: true })
    const cfg = await svc.deleteModel('b')
    expect(cfg.models.find(m => m.id === 'b')).toBeUndefined()
    expect(readDisk().defaultModelId).toBeUndefined()
    // 仍保留一个默认（daemon 默认模型），不会出现「没有默认」的状态
    expect(cfg.models.some(m => m.isDefault)).toBe(true)
  })
})
