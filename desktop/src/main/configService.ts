/**
 * ConfigService — Desktop 统一配置层（D4.1 / D4.4）
 *
 * 职责：
 *  - 聚合「daemon 生效配置（config.get）」+「Desktop 本地设置（desktop-config.json）」，
 *    输出前端可用的 AvailableModel[] / WorkspaceRef，避免首页、Settings、daemon 各自解析一套配置。
 *  - 持久化 Desktop 侧新增的模型 / 默认模型 / 最近 workspace（落盘到 baseDir/desktop-config.json）。
 *  - 读取本地文件夹的 Git 信息（branch / dirty）供 Workspace Picker 展示。
 *
 * 安全约束：
 *  - 绝不回传 API Key 明文；UI 端一律 masked（sk-••••••••ABCD）。
 *  - 不写入 renderer localStorage、不进日志。
 *  - 不导入 electron（保持可在 vitest 中单测）。
 */
import { existsSync, readFileSync, writeFileSync, mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { execFileSync } from 'node:child_process'
import type { DaemonRpc } from './daemonRpc'
import type { AvailableModel, DesktopConfig, WorkspaceRef } from '../renderer/mocks/types'

export interface DesktopModelEntry {
  id: string
  label: string
  provider: string
  apiBase?: string
  /** 仅落盘/内存用，UI 端一律 masked，绝不回传明文 */
  apiKey?: string
  isDefault?: boolean
}

export interface DesktopSettings {
  models: DesktopModelEntry[]
  defaultModelId?: string
  lastWorkspace: WorkspaceRef | null
  recentWorkspaces: WorkspaceRef[]
  /** KamaClaude 仓库根目录；daemon 在这里 spawn（cwd），并优先用这里的 .venv */
  projectRoot?: string | null
  /** 用户指定的 Python 解释器绝对路径；为 null 时按 projectRoot/REPO_ROOT 自动探测 */
  daemonPython?: string | null
}

export interface ConnectionTestResult {
  ok: boolean
  message: string
}

function maskKey(key: string | undefined): string {
  if (!key) return ''
  if (key.length <= 4) return '•'.repeat(key.length)
  return `${key.slice(0, 3)}••••••••${key.slice(-4)}`
}

export class ConfigService {
  private readonly settingsPath: string

  constructor(private readonly rpc: DaemonRpc, baseDir: string) {
    this.settingsPath = join(baseDir, 'desktop-config.json')
  }

  // ---- Desktop 本地设置 ----

  private readSettings(): DesktopSettings {
    if (!existsSync(this.settingsPath)) {
      return { models: [], lastWorkspace: null, recentWorkspaces: [], projectRoot: null, daemonPython: null }
    }
    try {
      const raw = JSON.parse(readFileSync(this.settingsPath, 'utf8')) as Partial<DesktopSettings>
      return {
        models: raw.models ?? [],
        defaultModelId: raw.defaultModelId,
        lastWorkspace: raw.lastWorkspace ?? null,
        recentWorkspaces: raw.recentWorkspaces ?? [],
        projectRoot: raw.projectRoot ?? null,
        daemonPython: raw.daemonPython ?? null,
      }
    } catch {
      return { models: [], lastWorkspace: null, recentWorkspaces: [], projectRoot: null, daemonPython: null }
    }
  }

  private writeSettings(s: DesktopSettings): void {
    try {
      mkdirSync(join(this.settingsPath, '..'), { recursive: true })
      writeFileSync(this.settingsPath, JSON.stringify(s, null, 2), 'utf8')
    } catch {
      // 落盘失败不应阻断 UI；后续可加 toast
    }
  }

  // ---- 统一配置快照（D4.1） ----

  /** 合并 daemon 生效配置 + Desktop 设置，返回前端可用的模型列表与 daemon 地址。 */
  async getConfig(): Promise<DesktopConfig> {
    const settings = this.readSettings()

    // 优先读取 daemon 生效配置（真实默认模型 / provider / key 是否存在）
    let backend: { default_model: string; provider: string; api_key_present: boolean; host: string; port: number } | null = null
    try {
      backend = await this.rpc.getConfig()
    } catch {
      backend = null
    }

    const models: AvailableModel[] = []
    const seen = new Set<string>()

    // 1) daemon 默认模型（若存在）
    if (backend) {
      models.push({
        id: backend.default_model,
        label: backend.default_model,
        provider: backend.provider,
        available: backend.api_key_present,
        isDefault: true,
        hasKey: backend.api_key_present,
      })
      seen.add(backend.default_model)
    }

    // 2) Desktop 侧新增 / 覆盖的模型（与 daemon 默认同名时以 Desktop 配置为准，不重复）
    for (const m of settings.models) {
      // 判定「已配置」：填了 Key、填了自定义 Base（本地网关/Ollama 等常常不需要 Key），
      // 或者 daemon 自己已经有可用凭据。这样用户新加的 API 才会出现在首页模型选择里。
      const available = Boolean(m.apiKey) || Boolean(m.apiBase) || (backend?.api_key_present ?? false)
      const entry: AvailableModel = {
        id: m.id,
        label: m.label || m.id,
        provider: m.provider,
        available,
        isDefault: false,
        apiBase: m.apiBase,
        hasKey: Boolean(m.apiKey),
      }
      if (seen.has(m.id)) {
        const idx = models.findIndex(x => x.id === m.id)
        if (idx >= 0) models[idx] = entry
        else models.push(entry)
      } else {
        models.push(entry)
        seen.add(m.id)
      }
    }

    // 保证至多一个 default：优先 Desktop 指定，其次 daemon 默认
    const defaultId = settings.defaultModelId ?? backend?.default_model
    let hasDefault = false
    for (const m of models) {
      if (m.id === defaultId) {
        m.isDefault = true
        hasDefault = true
      } else {
        m.isDefault = false
      }
    }
    if (!hasDefault && models.length > 0) models[0].isDefault = true

    return {
      models,
      daemonHost: backend?.host ?? '127.0.0.1',
      daemonPort: backend?.port ?? 7437,
      lastWorkspace: settings.lastWorkspace,
      recentWorkspaces: settings.recentWorkspaces,
    }
  }

  /**
   * 新增 / 覆盖一个模型。
   * 编辑既有模型时若没有重新输入 Key（apiKey 为空），保留原来落盘的 Key，
   * 避免「改个显示名就把凭据清空」。Key 只落本地文件，返回值中不含明文。
   */
  async saveModel(entry: DesktopModelEntry): Promise<DesktopConfig> {
    const settings = this.readSettings()
    const idx = settings.models.findIndex(m => m.id === entry.id)
    const prev = idx >= 0 ? settings.models[idx] : undefined
    const keepKey = entry.apiKey === undefined || entry.apiKey === ''
    const next: DesktopModelEntry = {
      id: entry.id,
      label: entry.label || entry.id,
      provider: entry.provider,
      apiBase: entry.apiBase,
      apiKey: keepKey ? prev?.apiKey : entry.apiKey,
      isDefault: entry.isDefault,
    }
    if (idx >= 0) settings.models[idx] = next
    else settings.models.push(next)
    // 勾选「设为默认」才改默认；取消勾选不会把默认清空（始终保留一个默认模型）
    if (entry.isDefault) settings.defaultModelId = entry.id
    this.writeSettings(settings)
    return this.getConfig()
  }

  /** 删除一个 Desktop 侧新增的模型（daemon 自带默认模型不受影响） */
  async deleteModel(id: string): Promise<DesktopConfig> {
    const settings = this.readSettings()
    settings.models = settings.models.filter(m => m.id !== id)
    if (settings.defaultModelId === id) delete settings.defaultModelId
    this.writeSettings(settings)
    return this.getConfig()
  }

  /** 设置默认模型 */
  async setDefaultModel(id: string): Promise<DesktopConfig> {
    const settings = this.readSettings()
    settings.defaultModelId = id
    this.writeSettings(settings)
    return this.getConfig()
  }

  /** 持久化最近 workspace（去重，最多 8 个） */
  persistRecentWorkspace(ws: WorkspaceRef): void {
    const settings = this.readSettings()
    settings.lastWorkspace = ws
    settings.recentWorkspaces = [ws, ...settings.recentWorkspaces.filter(w => w.path !== ws.path)].slice(0, 8)
    this.writeSettings(settings)
  }

  /** 设置 KamaClaude 仓库根目录（用于 daemon spawn 的 cwd 与 .venv 探测） */
  setProjectRoot(path: string | null): void {
    const settings = this.readSettings()
    settings.projectRoot = path
    this.writeSettings(settings)
  }

  /** 设置 daemon 使用的 Python 解释器绝对路径；传 null 表示改回自动探测 */
  setDaemonPython(path: string | null): void {
    const settings = this.readSettings()
    settings.daemonPython = path
    this.writeSettings(settings)
  }

  /** 读取当前持久化设置（供 main 端做 spawn 决策；不暴露给 renderer） */
  getSettings(): DesktopSettings {
    return this.readSettings()
  }

  /** 连接测试：best-effort，仅检查对应 provider 是否有 Key（不真正调用 provider） */
  async testConnection(entry: DesktopModelEntry): Promise<ConnectionTestResult> {
    const hasKey = Boolean(entry.apiKey)
    if (hasKey) return { ok: true, message: '配置已保存，可尝试发送消息验证。' }
    return { ok: false, message: '未提供 API Key，无法使用该模型。' }
  }

  // ---- Workspace Git 信息（D4.4） ----

  /** 读取本地文件夹的 Git 信息；非 Git 仓库返回 isGit=false，不视为错误。 */
  getWorkspaceGitInfo(path: string): WorkspaceRef {
    const name = path.split(/[\\/]/).filter(Boolean).pop() ?? path
    const run = (args: string[]): string => {
      try {
        return execFileSync('git', args, { cwd: path, encoding: 'utf8' }).trim()
      } catch {
        return ''
      }
    }
    const topLevel = run(['rev-parse', '--show-toplevel'])
    if (!topLevel) {
      return { name, path }
    }
    const branch = run(['branch', '--show-current']) || 'main'
    const dirty = run(['status', '--porcelain']).length > 0
    return { name, path, git: { branch, dirty } }
  }
}
