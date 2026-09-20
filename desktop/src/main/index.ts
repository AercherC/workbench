import { app, BrowserWindow, ipcMain, shell, dialog } from 'electron'
import { join } from 'path'
import { existsSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import { homedir } from 'node:os'

// D3：真实 daemon 接入层
import { DaemonManager } from './daemonManager'
import { DaemonRpc } from './daemonRpc'
import { ConfigService } from './configService'
import { toMockEvent } from './eventAdapter'
import type { DaemonEvent } from './types'

// 当前窗口引用，避免被 GC 回收
let mainWindow: BrowserWindow | null = null

// ---- D3：daemon 生命周期 + 命令层 ----
// out/main/index.js → 上溯三级到达工作区根（desktop/out/main → workspace root）
const REPO_ROOT = join(__dirname, '..', '..', '..')
const DAEMON_HOST = process.env.KAMA_HOST || '127.0.0.1'
const DAEMON_PORT = Number(process.env.KAMA_PORT || 7437)

// 优先用项目自带 venv 的解释器，否则退回系统 python
const VENV_PY = join(REPO_ROOT, '.venv', 'Scripts', 'python.exe')
const DEFAULT_DAEMON_COMMAND = existsSync(VENV_PY) ? VENV_PY : (process.env.KAMA_PYTHON || 'python')

const daemonManager = new DaemonManager({
  host: DAEMON_HOST,
  port: DAEMON_PORT,
  command: DEFAULT_DAEMON_COMMAND,
  args: ['-m', 'kama_claude.core.app'],
  cwd: REPO_ROOT,
})
const daemonRpc = new DaemonRpc(daemonManager.getClient())

// D4：统一配置层 + Workspace。落盘目录用 userData（不依赖 electron renderer / 不写日志）
// 注意：app.getPath 必须在 app ready 之后才能安全调用，故 configService 延迟到
// app.whenReady() 内实例化（见下方 whenReady 回调）。此处仅声明。
let configService: ConfigService | null = null
function getConfigService(): ConfigService {
  if (!configService) throw new Error('ConfigService 尚未初始化（app 未 ready）')
  return configService
}

let _detectedRoot: string | null | undefined

/**
 * 自动定位 KamaClaude 仓库根（仅当用户没有显式配置时探测一次，结果缓存）。
 *
 * 为什么需要它：打包后 __dirname 落在 resources/app.asar 内，REPO_ROOT 上溯三级
 * 拿到的是 resources 目录而不是仓库根，里面的 .venv / src/kama_claude 都不存在，
 * daemon 会起不来。所以补一层候选扫描，让"装完就能用"。
 *
 * 候选顺序：KAMA_PROJECT_ROOT → REPO_ROOT 及其上级（开发模式直接命中）→
 * 主目录下常见代码位 → 各盘符 /code/kamaclaude（本机仓库通常在这里）。
 * 命中条件：存在 .venv 解释器，或存在 src/kama_claude 源码目录。
 */
function autoDetectProjectRoot(): string | null {
  if (_detectedRoot !== undefined) return _detectedRoot
  const isWin = process.platform === 'win32'
  const venvOf = (d: string) => isWin
    ? join(d, '.venv', 'Scripts', 'python.exe')
    : join(d, '.venv', 'bin', 'python')
  const looksLikeRepo = (d: string) =>
    existsSync(venvOf(d)) || existsSync(join(d, 'src', 'kama_claude'))

  const candidates: string[] = []
  const envRoot = process.env.KAMA_PROJECT_ROOT?.trim()
  if (envRoot) candidates.push(envRoot)

  candidates.push(REPO_ROOT)
  let cur = REPO_ROOT
  for (let i = 0; i < 4; i++) { cur = join(cur, '..'); candidates.push(cur) }

  const home = homedir()
  for (const base of [join(home, 'code'), join(home, 'dev'), join(home, 'projects'),
                      join(home, 'Desktop'), join(home, 'Documents')]) {
    candidates.push(base, join(base, 'kamaclaude'),
                    join(base, 'kamaclaude', 'KamaClaude-main', 'KamaClaude-main'))
  }
  if (isWin) {
    for (const d of ['C', 'D', 'E', 'F', 'G']) {
      const drive = `${d}:/`
      if (!existsSync(drive)) continue
      candidates.push(join(drive, 'code', 'kamaclaude', 'KamaClaude-main', 'KamaClaude-main'))
      candidates.push(join(drive, 'code', 'kamaclaude'))
    }
  }

  for (const c of candidates) {
    if (c && looksLikeRepo(c)) { _detectedRoot = c; return c }
  }
  _detectedRoot = null
  return null
}

// ---- D5.1：daemon 启动配置（项目根 + Python 路径），持久化在 desktop-config.json ----
// resolveDaemonSpawn 根据当前配置与默认探测，给出要 spawn 的 command/args/cwd。
// 优先级：KAMA_PYTHON 环境变量 > settings.daemonPython > settings.projectRoot/.venv > 'python'。
// 这个函数只算"想用哪条命令"，真正的 spawn 走 daemonManager。
function resolveDaemonSpawn(): {
  command: string
  args: string[]
  cwd: string
  projectRoot: string
  pythonPath: string
  venvDetected: boolean
} {
  const settings = configService ? configService.getSettings() : { projectRoot: null, daemonPython: null }
  const explicitPy = process.env.KAMA_PYTHON?.trim() || settings.daemonPython || null
  // 未显式配置时自动探测（打包后 REPO_ROOT 不再指向仓库根，这一步是"开箱即用"的关键）
  const projectRoot = settings.projectRoot?.trim() || autoDetectProjectRoot() || REPO_ROOT
  const isWin = process.platform === 'win32'
  const venvPy = isWin
    ? join(projectRoot, '.venv', 'Scripts', 'python.exe')
    : join(projectRoot, '.venv', 'bin', 'python')

  let pythonPath: string
  let venvDetected = false
  if (explicitPy) {
    pythonPath = explicitPy
  } else if (existsSync(venvPy)) {
    pythonPath = venvPy
    venvDetected = true
  } else {
    pythonPath = 'python'
  }
  return {
    command: pythonPath,
    args: ['-m', 'kama_claude.core.app'],
    cwd: projectRoot,
    projectRoot,
    pythonPath,
    venvDetected,
  }
}

// 改完配置后让 daemon 用新配置重启：更新 spawn 参数 → 杀掉旧 child → 清空 ensure 缓存 → 触发启动
async function reconfigureDaemon(): Promise<void> {
  if (!configService) return
  const s = resolveDaemonSpawn()
  daemonManager.setSpawn({ command: s.command, args: s.args, cwd: s.cwd })
  ensureDaemonPromise = null
  try {
    await ensureDaemon()
  } catch {
    // 让 UI 通过 diagnose 看错误；状态条已经是 error / connecting
  }
}

// daemon 推送的事件经 eventAdapter 转成 MockEvent，并带上 session_id / run_id 作为
// sidecar，供 renderer 把事件路由到正确的 Tab（D4 多 Tab 多会话）。
// 注意：DaemonRpc.onMockEvent 只暴露 MockEvent，这里直接订阅 KamaClient 的 'event'
// 以拿到原始 DaemonEvent 的 session_id / run_id 元数据。
daemonManager.getClient().on('event', (raw: DaemonEvent) => {
  const mock = toMockEvent(raw)
  if (!mock) return
  const anyRaw = raw as unknown as Record<string, unknown>
  const sessionId = (anyRaw.session_id as string | undefined) ?? null
  const runId = (anyRaw.run_id as string | undefined) ?? null
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('daemon:event', { event: mock, session_id: sessionId, run_id: runId })
  }
})

// 确保 daemon 探活/拉起并订阅全量事件（幂等：多次调用复用同一 Promise）
let ensureDaemonPromise: Promise<void> | null = null
function ensureDaemon(): Promise<void> {
  if (!ensureDaemonPromise) {
    ensureDaemonPromise = (async () => {
      await daemonManager.start()
      // 订阅全量事件（daemon 用 fnmatch，'*' 匹配所有 event type；scope=global 全通）
      await daemonRpc.subscribe(['*'], 'global', null).catch(() => undefined)
    })()
  }
  return ensureDaemonPromise
}

// 创建主窗口：frame:false 启用自定义标题栏
function createWindow(): void {
  // 图标路径：dev 时用 build/icon.png，打包后用 resourcesPath
  const iconPath = app.isPackaged
    ? join(process.resourcesPath, 'build', 'icon.png')
    : join(__dirname, '../../build/icon.png')

  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 960,
    minHeight: 600,
    show: false, // 等 ready-to-show 再显示，避免白屏闪烁
    frame: false, // 自定义标题栏
    titleBarStyle: 'hidden', // macOS 保留交通灯（V1 以 Windows 为主）
    backgroundColor: '#f7f7f6', // DESIGN.md --bg，避免启动白闪
    autoHideMenuBar: true,
    icon: iconPath,
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      sandbox: false,
      contextIsolation: true,
      nodeIntegration: false
    }
  })

  // 窗口准备好后再显示，避免视觉闪烁
  mainWindow.on('ready-to-show', () => {
    mainWindow?.show()
  })

  // 允许外部链接在系统浏览器打开（D1 暂无链接，预留）
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url)
    return { action: 'deny' }
  })

  // 开发环境加载 dev server，生产环境加载打包文件
  // D2 demo: --scenario=<name> 注入初始场景
  const scenario = app.commandLine.getSwitchValue('scenario')
  if (process.env.ELECTRON_RENDERER_URL) {
    const url = scenario
      ? `${process.env.ELECTRON_RENDERER_URL}#scenario=${scenario}`
      : process.env.ELECTRON_RENDERER_URL
    mainWindow.loadURL(url)
  } else {
    const opts = scenario ? { hash: `scenario=${scenario}` } : undefined
    mainWindow.loadFile(join(__dirname, '../renderer/index.html'), opts)
  }
}

// 窗口控制 IPC：由 renderer TitleBar 触发
// DESIGN.md：Windows 原生窗口控件（最小化 / 最大化 / 关闭）
ipcMain.on('window:minimize', () => {
  mainWindow?.minimize()
})

ipcMain.on('window:maximize-toggle', () => {
  if (!mainWindow) return
  if (mainWindow.isMaximized()) {
    mainWindow.unmaximize()
  } else {
    mainWindow.maximize()
  }
})

ipcMain.on('window:close', () => {
  mainWindow?.close()
})

// 查询窗口是否最大化（用于 renderer 显示正确的按钮图标）
ipcMain.handle('window:is-maximized', () => {
  return mainWindow?.isMaximized() ?? false
})

// ---- D3：daemon IPC 层 ----
// renderer 通过 preload 的 window.daemonApi 调用，main 这里统一委托给 DaemonRpc。
// 命令以 { method, params } 形式透传，避免逐一注册 11 个 handler。
const daemonCommandHandlers: Record<string, (params: Record<string, unknown>) => Promise<unknown>> = {
  ping: () => daemonRpc.ping(),
  run: (p) => daemonRpc.runAgent(
    String(p.goal ?? ''),
    (p.workspace_path as string | null) ?? null,
  ),
  subscribe: (p) => daemonRpc.subscribe(
    (p.topics as string[]) ?? ['*'],
    (p.scope as string) ?? 'global',
    (p.replay_from_run as string | null) ?? null,
  ),
  createSession: (p) => daemonRpc.createSession(
    (p.mode as string) ?? 'chat',
    (p.title as string) ?? '',
    (p.workspace_path as string | null) ?? null,
  ),
  listSessions: () => daemonRpc.listSessions(),
  resumeSession: (p) => daemonRpc.resumeSession(String(p.session_id ?? '')),
  sendMessage: (p) => daemonRpc.sendMessage(String(p.session_id ?? ''), String(p.content ?? '')),
  getHistory: (p) => daemonRpc.getHistory(String(p.session_id ?? '')),
  closeSession: (p) => daemonRpc.closeSession(String(p.session_id ?? '')),
  respondPermission: (p) => daemonRpc.respondPermission(String(p.tool_use_id ?? ''), String(p.decision ?? '')),
  compactSession: (p) => daemonRpc.compactSession(String(p.session_id ?? ''), (p.focus as string) ?? ''),
  // D4.1 生效配置摘要（此前遗漏，导致 preload 的 daemonApi.getConfig 会报 unknown daemon method）
  'config.get': () => daemonRpc.getConfig(),
}

ipcMain.handle('daemon:invoke', async (_event, method: string, params: Record<string, unknown> = {}) => {
  const h = daemonCommandHandlers[method]
  if (!h) throw new Error(`unknown daemon method: ${method}`)
  return h(params)
})

// 拉起 / 复用 daemon，返回最终状态（'ready' | 'error' | 'starting' | 'down'）
ipcMain.handle('daemon:start', async () => {
  await ensureDaemon()
  return daemonManager.getStatus()
})

// 查询 daemon 当前状态
ipcMain.handle('daemon:status', async () => daemonManager.getStatus())

// ---- D4：Desktop 配置层 + Workspace Picker ----
// 统一配置：聚合 daemon 生效配置 + Desktop 本地设置，输出可用模型（不含 Key 明文）
ipcMain.handle('desktop:get-config', async () => getConfigService().getConfig())

ipcMain.handle('desktop:save-model', async (_event, entry: Record<string, unknown>) =>
  getConfigService().saveModel(entry as never))

// 删除 Desktop 侧新增的模型配置（D5）
ipcMain.handle('desktop:delete-model', async (_event, id: string) =>
  getConfigService().deleteModel(id))

ipcMain.handle('desktop:set-default-model', async (_event, id: string) =>
  getConfigService().setDefaultModel(id))

ipcMain.handle('desktop:test-connection', async (_event, entry: Record<string, unknown>) =>
  getConfigService().testConnection(entry as never))

// 读取本地文件夹 Git 信息（branch / dirty），非 Git 仓库返回无 git，不视为错误
ipcMain.handle('desktop:workspace-git', async (_event, path: string) =>
  getConfigService().getWorkspaceGitInfo(path))

// 原生文件夹选择器（D4.4）：dialog.showOpenDialog({ properties: ['openDirectory'] })
ipcMain.handle('desktop:choose-workspace', async () => {
  const result = await dialog.showOpenDialog(mainWindow!, {
    title: '选择工作目录',
    properties: ['openDirectory'],
  })
  if (result.canceled || result.filePaths.length === 0) return null
  return result.filePaths[0]
})

// 持久化最近 workspace（去重，最多 8 个）
ipcMain.handle('desktop:persist-workspace', async (_event, ref: { path: string; name: string }) => {
  getConfigService().persistRecentWorkspace(ref as never)
})

// ---- D5.1：daemon 启动配置（项目根 + Python 路径） ----

// 让用户选择 KamaClaude 仓库根目录（用于 daemon spawn 的 cwd 与 .venv 探测）
ipcMain.handle('desktop:pick-project-root', async () => {
  const result = await dialog.showOpenDialog(mainWindow!, {
    title: '选择 KamaClaude 仓库根目录',
    properties: ['openDirectory'],
  })
  if (result.canceled || result.filePaths.length === 0) return null
  return result.filePaths[0]
})

ipcMain.handle('desktop:set-project-root', async (_event, path: string | null) => {
  getConfigService().setProjectRoot(path && path.trim() ? path.trim() : null)
  await reconfigureDaemon()
  return { ok: true }
})

ipcMain.handle('desktop:set-daemon-python', async (_event, path: string | null) => {
  getConfigService().setDaemonPython(path && path.trim() ? path.trim() : null)
  await reconfigureDaemon()
  return { ok: true }
})

// 诊断：把当前 daemon 的解析结果 + 实际可执行性 + 最近日志打包给 UI
ipcMain.handle('desktop:diagnose-daemon', async () => {
  const s = resolveDaemonSpawn()
  let pythonOk = false
  let pythonVersion = ''
  try {
    const r = spawnSync(s.command, ['-V'], { encoding: 'utf8', timeout: 5000 })
    pythonOk = r.status === 0
    pythonVersion = (r.stdout || r.stderr || '').trim()
  } catch { /* keep false */ }
  // 验证在目标 cwd 下能否 import kama_claude（10s 超时）
  let importOk = false
  let importError = ''
  try {
    const r = spawnSync(s.command, ['-c', 'import kama_claude'], {
      cwd: s.cwd, encoding: 'utf8', timeout: 10000,
    })
    importOk = r.status === 0
    importError = (r.stderr || r.stdout || '').trim()
  } catch (e) {
    importError = String(e)
  }
  const lastLog = daemonManager.getLog().slice(-3).join('\n')
  return {
    ...s,
    pythonOk,
    pythonVersion,
    importOk,
    importError,
    daemonStatus: daemonManager.getStatus(),
    lastLog,
  }
})

// 监听 maximize / unmaximize 事件，推送给 renderer 更新按钮
app.whenReady().then(() => {
  configService = new ConfigService(daemonRpc, app.getPath('userData'))
  createWindow()

  if (mainWindow) {
    mainWindow.on('maximize', () => {
      mainWindow?.webContents.send('window:maximized-changed', true)
    })
    mainWindow.on('unmaximize', () => {
      mainWindow?.webContents.send('window:maximized-changed', false)
    })
  }

  // D3：后台拉起 / 复用 daemon，不阻塞窗口展示；renderer 挂载后会再调 daemon:start 同步状态
  void ensureDaemon()

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow()
    }
  })
})

// 所有窗口关闭时退出（Windows / Linux 行为）
app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit()
  }
})

// 退出前尽量温和关闭 daemon 子进程（不阻塞退出流程）
app.on('before-quit', () => {
  void daemonManager.stop().catch(() => undefined)
})
