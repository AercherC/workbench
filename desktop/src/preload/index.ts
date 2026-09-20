import { contextBridge, ipcRenderer } from 'electron'

// preload 安全桥：只暴露类型化的接口给 renderer
// DESIGN.md 约束：contextIsolation + nodeIntegration:false，不暴露 Node API
const windowApi = {
  // 窗口控制
  minimize: () => ipcRenderer.send('window:minimize'),
  maximizeToggle: () => ipcRenderer.send('window:maximize-toggle'),
  close: () => ipcRenderer.send('window:close'),
  isMaximized: () => ipcRenderer.invoke('window:is-maximized'),
  // 监听最大化状态变化
  onMaximizedChange: (callback: (isMaximized: boolean) => void) => {
    const handler = (_event: unknown, value: boolean) => callback(value)
    ipcRenderer.on('window:maximized-changed', handler)
    return () => ipcRenderer.removeListener('window:maximized-changed', handler)
  }
}

/**
 * daemonApi — D3 接入真实 kama-core 的类型化桥。
 *
 * renderer 调用这些方法即触发 main 进程的 ipcMain.handle('daemon:*')，
 * 再由 DaemonManager + DaemonRpc 转成 TCP JSON-RPC 发给 daemon。
 * onEvent 订阅 daemon 推送的事件（已转成 MockEvent），用于驱动 UI。
 *
 * 仅在 Electron 运行（preload 注入）时存在；vitest/jsdom 与离线 D2 演示里不存在，
 * 因此 renderer 必须做 `if (window.daemonApi)` 判断，缺失时回退到 D2 mock 路径。
 */
/**
 * daemon 推送事件的载荷。
 * event 为已适配成 renderer 认识的 MockEvent；session_id / run_id 是 D4 多 Tab
 * 路由所需的 sidecar 元数据（daemon 事件各自携带其一或两者）。
 * event 用 unknown 而非具体 MockEvent 类型，避免 preload 层反向依赖 renderer 类型。
 */
export interface DaemonEventPayload {
  event: unknown
  session_id: string | null
  run_id: string | null
}

/** 历史会话摘要（与 daemon SessionSummary 对齐） */
export interface SessionSummary {
  session_id: string
  title: string
  status: string
  updated_at: string
}

export interface DaemonApi {
  /** 探测 / 拉起 daemon，返回其就绪状态 */
  start(): Promise<'down' | 'starting' | 'ready' | 'error'>
  /** 健康检查 */
  ping(): Promise<unknown>
  /** 跑一次 agent run（one-shot 会话），返回 run_id；workspace 缺省由 client 解析 */
  run(goal: string, workspacePath?: string | null): Promise<{ run_id: string }>
  /** 订阅事件流（返回 { subscription_id, replayed_count }） */
  subscribe(topics?: string[], scope?: string, replay_from_run?: string | null): Promise<unknown>
  /** 新建会话（workspace_path 可选，绑定到会话，不修改 daemon 全局 cwd） */
  createSession(mode?: string, title?: string, workspacePath?: string | null): Promise<{ session_id: string; status: string }>
  /** 列出历史会话 */
  listSessions(): Promise<{ sessions: SessionSummary[] }>
  /** 恢复会话 */
  resumeSession(session_id: string): Promise<{ session_id: string; status: string }>
  /** 向会话发一条用户消息 */
  sendMessage(session_id: string, content: string): Promise<{ run_id: string }>
  /** 取会话历史 */
  getHistory(session_id: string): Promise<{ messages: unknown[] }>
  /** 关闭会话 */
  closeSession(session_id: string): Promise<{ status: string }>
  /** 回应权限请求（tool_use_id + allow_once/deny_once/...） */
  respondPermission(tool_use_id: string, decision: string): Promise<unknown>
  /** 手动压缩会话 */
  compactSession(session_id: string, focus?: string): Promise<{ summary_tokens: number; saved_tokens: number }>
  /** 读取 daemon 生效配置摘要（真实默认模型 / provider / key 是否存在，不含明文） */
  getConfig(): Promise<{ default_model: string; provider: string; api_key_present: boolean; host: string; port: number }>
  /** 订阅 daemon 事件，返回取消订阅函数 */
  onEvent(callback: (payload: DaemonEventPayload) => void): () => void
}

/** Desktop 侧能力（D4.1 / D4.4）：配置层 + 原生 Workspace 选择，与 daemon 命令正交。 */
export interface DesktopModelEntry {
  id: string
  label: string
  provider: string
  apiBase?: string
  apiKey?: string
  isDefault?: boolean
}

export interface DesktopApi {
  /** 统一配置快照：可用模型列表 + daemon 地址 + 最近 workspace（不含 Key 明文） */
  getConfig(): Promise<{
    models: {
      id: string; label: string; provider: string; available: boolean; isDefault: boolean
      apiBase?: string; hasKey?: boolean
    }[]
    daemonHost: string
    daemonPort: number
    lastWorkspace: { path: string; name: string; git?: { branch?: string; dirty?: boolean } } | null
    recentWorkspaces: { path: string; name: string; git?: { branch?: string; dirty?: boolean } }[]
  }>
  /** 新增 / 覆盖一个模型（Key 落盘，但返回值中已 masked） */
  saveModel(entry: DesktopModelEntry): Promise<unknown>
  /** 删除一个 Desktop 侧新增的模型（D5） */
  deleteModel(id: string): Promise<unknown>
  /** 设置默认模型 */
  setDefaultModel(id: string): Promise<unknown>
  /** 连接测试（best-effort，仅检查 Key 是否存在） */
  testConnection(entry: DesktopModelEntry): Promise<{ ok: boolean; message: string }>
  /** 原生文件夹选择器，返回选中路径或 null */
  chooseWorkspace(): Promise<string | null>
  /** 读取指定路径的 Git 信息（branch / dirty），非 Git 仓库返回无 git */
  getWorkspaceGitInfo(path: string): Promise<{ path: string; name: string; git?: { branch?: string; dirty?: boolean } }>
  /** 持久化最近 workspace（去重，最多 8 个） */
  persistWorkspace(ref: { path: string; name: string; git?: { branch?: string; dirty?: boolean } }): Promise<void>

  // ---- D5.1：daemon 启动配置 ----
  /** 让用户挑一个目录当作 KamaClaude 仓库根目录（dialog.showOpenDialog） */
  pickProjectRoot(): Promise<string | null>
  /** 持久化项目根目录；非 null 会触发 daemon 用新 cwd/venv 重启 */
  setProjectRoot(path: string | null): Promise<{ ok: boolean }>
  /** 持久化 Python 解释器绝对路径；传 null 改回自动探测 */
  setDaemonPython(path: string | null): Promise<{ ok: boolean }>
  /** 当前 daemon 启动配置的诊断结果（命令/cwd/可达性/import 测试/最近日志） */
  diagnoseDaemon(): Promise<{
    command: string
    args: string[]
    cwd: string
    projectRoot: string
    pythonPath: string
    venvDetected: boolean
    pythonOk: boolean
    pythonVersion: string
    importOk: boolean
    importError: string
    daemonStatus: 'down' | 'starting' | 'ready' | 'error'
    lastLog: string
  }>
}

const daemonApi: DaemonApi = {
  start: () => ipcRenderer.invoke('daemon:start'),
  ping: () => ipcRenderer.invoke('daemon:invoke', 'ping', {}),
  run: (goal: string, workspacePath = null) =>
    ipcRenderer.invoke('daemon:invoke', 'run', { goal, workspace_path: workspacePath }),
  subscribe: (topics = ['*'], scope = 'global', replay_from_run = null) =>
    ipcRenderer.invoke('daemon:invoke', 'subscribe', { topics, scope, replay_from_run }),
  createSession: (mode = 'chat', title = '', workspacePath = null) =>
    ipcRenderer.invoke('daemon:invoke', 'createSession', { mode, title, workspace_path: workspacePath }),
  listSessions: () => ipcRenderer.invoke('daemon:invoke', 'listSessions', {}),
  resumeSession: (session_id: string) =>
    ipcRenderer.invoke('daemon:invoke', 'resumeSession', { session_id }),
  sendMessage: (session_id: string, content: string) =>
    ipcRenderer.invoke('daemon:invoke', 'sendMessage', { session_id, content }),
  getHistory: (session_id: string) =>
    ipcRenderer.invoke('daemon:invoke', 'getHistory', { session_id }),
  closeSession: (session_id: string) =>
    ipcRenderer.invoke('daemon:invoke', 'closeSession', { session_id }),
  respondPermission: (tool_use_id: string, decision: string) =>
    ipcRenderer.invoke('daemon:invoke', 'respondPermission', { tool_use_id, decision }),
  compactSession: (session_id: string, focus = '') =>
    ipcRenderer.invoke('daemon:invoke', 'compactSession', { session_id, focus }),
  getConfig: () => ipcRenderer.invoke('daemon:invoke', 'config.get', {}),
  onEvent: (callback: (payload: DaemonEventPayload) => void) => {
    const handler = (_event: unknown, payload: unknown) => callback(payload as DaemonEventPayload)
    ipcRenderer.on('daemon:event', handler)
    return () => ipcRenderer.removeListener('daemon:event', handler)
  },
}

const desktopApi: DesktopApi = {
  getConfig: () => ipcRenderer.invoke('desktop:get-config'),
  saveModel: (entry: DesktopModelEntry) => ipcRenderer.invoke('desktop:save-model', entry),
  deleteModel: (id: string) => ipcRenderer.invoke('desktop:delete-model', id),
  setDefaultModel: (id: string) => ipcRenderer.invoke('desktop:set-default-model', id),
  testConnection: (entry: DesktopModelEntry) => ipcRenderer.invoke('desktop:test-connection', entry),
  chooseWorkspace: () => ipcRenderer.invoke('desktop:choose-workspace'),
  getWorkspaceGitInfo: (path: string) => ipcRenderer.invoke('desktop:workspace-git', path),
  persistWorkspace: (ref: { path: string; name: string; git?: { branch?: string; dirty?: boolean } }) =>
    ipcRenderer.invoke('desktop:persist-workspace', ref),

  pickProjectRoot: () => ipcRenderer.invoke('desktop:pick-project-root'),
  setProjectRoot: (path: string | null) => ipcRenderer.invoke('desktop:set-project-root', path),
  setDaemonPython: (path: string | null) => ipcRenderer.invoke('desktop:set-daemon-python', path),
  diagnoseDaemon: () => ipcRenderer.invoke('desktop:diagnose-daemon'),
}

if (process.contextIsolated) {
  contextBridge.exposeInMainWorld('windowApi', windowApi)
  contextBridge.exposeInMainWorld('daemonApi', daemonApi)
  contextBridge.exposeInMainWorld('desktopApi', desktopApi)
} else {
  // @ts-ignore fallback
  window.windowApi = windowApi
  // @ts-ignore fallback
  window.daemonApi = daemonApi
  // @ts-ignore fallback
  window.desktopApi = desktopApi
}

export type WindowApi = typeof windowApi
