/**
 * uiStore — 侧边栏 / Popover / 连接状态 / 上下文 chip / Workspace / 模型 的纯函数操作
 *
 * 同样不引入状态库：这些都是「一次 setState 就能表达」的局部 UI 状态。
 * D4 起：用 WorkspaceRef 取代此前的 ProjectState（Workspace 非必填，null 回退默认目录），
 * 并用 AvailableModel 取代写死的 mockModels（首页只展示 available=true）。
 */
import type {
  ConnectionState,
  ContextChipData,
  WorkspaceRef,
  AvailableModel,
  SessionSummary,
  HistoryLoadState,
} from '../mocks/types'

export interface UiState {
  sidebarOpen: boolean
  openPopover: 'none' | 'model' | 'workspace' | 'settings'
  connection: ConnectionState
  currentModel: string
  /** 当前选中的工作目录；null 表示使用 daemon 默认工作目录（D4.4 非必填） */
  currentWorkspace: WorkspaceRef | null
  /** 最近选择过的 workspace（用于 Picker 的 Recent 列表） */
  recentWorkspaces: WorkspaceRef[]
  /** 真实可用模型列表（来自统一配置层，D4.1） */
  availableModels: AvailableModel[]
  /** 历史会话摘要（Sidebar Recent，D4.2） */
  recentSessions: SessionSummary[]
  /** 历史加载状态（D4.2） */
  historyState: HistoryLoadState
  /** daemon 地址（来自 config.get，D4.1 Settings 展示） */
  daemonHost: string
  daemonPort: number
  contextChips: ContextChipData[]
}

export function createInitialUiState(
  currentModel: string,
  currentWorkspace: WorkspaceRef | null = null,
  availableModels: AvailableModel[] = [],
  connection: ConnectionState = 'connected'
): UiState {
  return {
    sidebarOpen: false,
    openPopover: 'none',
    connection,
    currentModel,
    currentWorkspace,
    recentWorkspaces: [],
    availableModels,
    recentSessions: [],
    historyState: 'loading',
    daemonHost: '127.0.0.1',
    daemonPort: 7437,
    contextChips: [],
  }
}

// ---- Sidebar / Popover ----

export function toggleSidebar(state: UiState): UiState {
  return { ...state, sidebarOpen: !state.sidebarOpen }
}

export function closeSidebar(state: UiState): UiState {
  return state.sidebarOpen || state.openPopover !== 'none'
    ? { ...state, sidebarOpen: false, openPopover: 'none' }
    : state
}

export function setPopover(state: UiState, which: 'none' | 'model' | 'workspace' | 'settings'): UiState {
  return { ...state, openPopover: which }
}

/** Esc：关抽屉 / 关浮层。注意：绝不裁决 Permission（D2 §11） */
export function handleEscape(state: UiState): UiState {
  if (state.openPopover !== 'none') return { ...state, openPopover: 'none' }
  if (state.sidebarOpen) return { ...state, sidebarOpen: false }
  return state
}

// ---- Connection ----

export function connectionLabel(state: ConnectionState): string {
  switch (state) {
    case 'connected': return '已连接'
    case 'connecting': return '连接中…'
    case 'error': return '连接错误'
    case 'disconnected': return '未连接'
  }
}

export function connectionDotVar(state: ConnectionState): string {
  switch (state) {
    case 'connected': return 'var(--success)'
    case 'connecting': return 'var(--warning)'
    case 'error': return 'var(--danger)'
    case 'disconnected': return 'var(--text-muted)'
  }
}

export function isDisconnected(state: ConnectionState): boolean {
  return state === 'disconnected'
}

// ---- Workspace（D4.4） ----

/** 选中一个 workspace（加入 Recent，去重、最多保留 8 个） */
export function selectWorkspace(state: UiState, ws: WorkspaceRef): UiState {
  const recent = [ws, ...state.recentWorkspaces.filter(w => w.path !== ws.path)].slice(0, 8)
  return { ...state, currentWorkspace: ws, recentWorkspaces: recent }
}

/** 清除当前 workspace，回退到默认工作目录 */
export function clearWorkspace(state: UiState): UiState {
  return { ...state, currentWorkspace: null }
}

// ---- Models（D4.1） ----

export function setAvailableModels(state: UiState, models: AvailableModel[]): UiState {
  return { ...state, availableModels: models }
}

export function setCurrentModel(state: UiState, id: string): UiState {
  return { ...state, currentModel: id }
}

// ---- History（D4.2） ----

export function setRecentSessions(state: UiState, sessions: SessionSummary[]): UiState {
  return {
    ...state,
    recentSessions: sessions,
    historyState: sessions.length > 0 ? 'loaded' : 'empty',
  }
}

export function setHistoryState(state: UiState, s: HistoryLoadState): UiState {
  return { ...state, historyState: s }
}

// ---- Context chips（D2 mock，不读真实文件） ----

export const MOCK_CHIP_POOL = ['loop.py', 'src/session/', 'manager.py', 'store.py', 'tests/session/']

export function addContextChip(state: UiState, chip: ContextChipData): UiState {
  if (state.contextChips.some(c => c.id === chip.id)) return state
  return { ...state, contextChips: [...state.contextChips, chip] }
}

export function removeContextChip(state: UiState, id: string): UiState {
  return { ...state, contextChips: state.contextChips.filter(c => c.id !== id) }
}

/** 演示用：从 mock 池里挑一个还没加过的 chip */
export function nextMockChip(state: UiState, mkId: () => string): ContextChipData | null {
  const used = new Set(state.contextChips.map(c => c.label))
  const label = MOCK_CHIP_POOL.find(l => !used.has(l))
  return label ? { id: mkId(), label } : null
}
