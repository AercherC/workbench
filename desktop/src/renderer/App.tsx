import { useState, useCallback, useEffect, useRef } from 'react'
import type { ConnectionState, WorkspaceRef, ModelOption } from './mocks/types'
import {
  mockWorkspace, mockAvailableModels, mockCurrentModel, mockRecentSessions,
} from './mocks/mockData'
import { buildScenario, failedSession, tabStatusForScenario } from './mocks/mockScenarios'
import {
  sendScript, allowScript, denyScript, type MockEvent, type TimedMockEvent,
} from './mocks/mockEvents'
import { isBusy, makeId } from './stores/runStore'
import {
  createInitialTabs, newSession, closeTab, selectTab,
  replaceActiveSession, addSession, dispatchEvent, activeSession,
  dispatchToTab, setTabSessionId, setTabWorkspace, resumeTab, resolveTargetTab,
} from './stores/sessionStore'
import {
  createInitialUiState, toggleSidebar, handleEscape,
  addContextChip, removeContextChip, nextMockChip,
  selectWorkspace, clearWorkspace, setAvailableModels, setCurrentModel,
  setRecentSessions, setHistoryState, setPopover,
} from './stores/uiStore'
import { historyToTimeline } from './lib/history'
import { TitleBar } from './components/TitleBar'
import { SidebarDrawer } from './components/SidebarDrawer'
import { NewSessionHome } from './components/NewSessionHome'
import { SessionWorkspace } from './components/SessionWorkspace'
import { SettingsPanel } from './components/SettingsPanel'
import { StatusBar } from './components/shell/StatusBar'
import { getDaemonApi, getDesktopApi, daemonStatusToConnection } from './api/daemonApi'
import './App.css'

const INITIAL_TAB_ID = 'draft-1'

// App — D2 根组件。mock 路径与真实 daemon/desktop 路径并存：
// - 无 window.daemonApi → 纯 mock（测试 / 离线演示，D2 行为零回归）
// - 有 window.daemonApi → 真实多轮会话 + 事件路由（D4.6）
// - 有 window.desktopApi → 真实模型配置 + 原生 Workspace 选择（D4.1 / D4.4）
export default function App() {
  const [collection, setCollection] = useState(() => createInitialTabs(INITIAL_TAB_ID))
  const [ui, setUi] = useState(() =>
    createInitialUiState(mockCurrentModel, mockWorkspace, mockAvailableModels, 'connected'),
  )

  const session = activeSession(collection)
  const isEmpty = !session || (session.isDraft && session.timeline.length === 0)
  const running = session ? isBusy(session.runState) : false
  const disconnected = ui.connection === 'disconnected'

  const timersRef = useRef<ReturnType<typeof setTimeout>[]>([])
  // D4：run_id → tabId 映射，事件只携带 run_id 时路由到正确 Tab
  const runToTab = useRef<Map<string, string>>(new Map())
  // D5：正在恢复的历史会话 id（侧边栏显示轻量 loading，不再伪造占位消息）
  const [resumingId, setResumingId] = useState<string | null>(null)

  const clearTimers = useCallback(() => {
    timersRef.current.forEach(t => clearTimeout(t))
    timersRef.current = []
  }, [])

  useEffect(() => clearTimers, [clearTimers])

  const playScript = useCallback((script: TimedMockEvent[]) => {
    clearTimers()
    script.forEach(({ at, event }) => {
      timersRef.current.push(
        setTimeout(() => setCollection(prev => dispatchEvent(prev, event)), at),
      )
    })
  }, [clearTimers])

  // ---- Tab 操作 ----
  const handleNewSession = useCallback(() => {
    clearTimers()
    setCollection(prev => newSession(prev, `draft-${Date.now()}`))
    setUi(prev => ({ ...prev, sidebarOpen: false }))
  }, [clearTimers])

  const handleCloseTab = useCallback((tabId: string) => {
    clearTimers()
    setCollection(prev => closeTab(prev, tabId))
  }, [clearTimers])

  const handleSelectTab = useCallback((tabId: string) => {
    clearTimers()
    setCollection(prev => selectTab(prev, tabId))
  }, [clearTimers])

  // ---- 提交 / 停止 ----
  const handleSend = useCallback((content: string) => {
    const api = getDaemonApi()
    // 真实 daemon 模式：每 Tab 绑定一个 daemon session，多轮复用同一 thread
    if (api) {
      clearTimers()
      const activeTabId = collection.activeTabId
      const tab = collection.tabs.find(t => t.id === activeTabId)
      const workspacePath = ui.currentWorkspace?.path ?? null
      const sessionId = tab?.daemonSessionId

      const sendTo = (sid: string) => {
        api.sendMessage(sid, content)
          .then((r: { run_id: string }) => {
            runToTab.current.set(r.run_id, activeTabId)
          })
          .catch(() => {
            setCollection(prev => dispatchToTab(prev, activeTabId, {
              type: 'run.failed',
              reason: '消息发送失败，请检查 kama-core 连接。',
            }))
          })
      }

      if (sessionId) {
        sendTo(sessionId)
        return
      }
      // 首次发送：先建真实会话（绑定当前 workspace），再发首条消息
      api.createSession('chat', content.slice(0, 20), workspacePath)
        .then((r: { session_id: string }) => {
          setCollection(prev => {
            let next = setTabSessionId(prev, activeTabId, r.session_id)
            if (ui.currentWorkspace) next = setTabWorkspace(next, activeTabId, ui.currentWorkspace)
            return next
          })
          sendTo(r.session_id)
        })
        .catch(() => {
          setCollection(prev => dispatchToTab(prev, activeTabId, {
            type: 'run.failed',
            reason: '无法创建会话，请检查 kama-core 是否已启动。',
          }))
        })
      return
    }
    playScript(sendScript(content))
  }, [playScript, clearTimers, setCollection, collection.activeTabId, collection.tabs, ui.currentWorkspace])

  const handleStop = useCallback(() => {
    clearTimers()
    setCollection(prev => dispatchEvent(prev, { type: 'run.stopped' }))
  }, [clearTimers])

  // ---- 历史会话恢复（D4.2 / D5 修订） ----
  // 不再伪造一条「正在恢复会话…」的用户消息（它会把会话钉在 running 态，
  // 用户还会以为系统在「恢复历史」）。改为侧边栏条目上的轻量 loading，
  // 并且当前 Tab 若还是空草稿就原地复用，不新开 Tab。
  const handleResume = useCallback((sessionId: string) => {
    const api = getDaemonApi()
    if (!api) return
    setResumingId(sessionId)
    api.resumeSession(sessionId)
      .then(() => api.getHistory(sessionId))
      .then((res: { messages: unknown[] }) => {
        const timeline = historyToTimeline(res.messages ?? [])
        const title = timeline.find(t => t.kind === 'user')?.content.slice(0, 40) ?? '恢复的历史会话'
        setCollection(prev => resumeTab(prev, {
          id: `resume-${sessionId}`,
          sessionId,
          title,
          timeline,
          workspace: ui.currentWorkspace ?? undefined,
          reuseEmptyDraft: true,
        }))
      })
      .catch(() => {
        setCollection(prev => dispatchToTab(prev, prev.activeTabId, {
          type: 'run.failed',
          reason: '历史会话恢复失败，请确认 kama-core 仍在运行。',
        }))
      })
      .finally(() => setResumingId(null))
  }, [setCollection, ui.currentWorkspace])

  // ---- 权限裁决 ----
  const handleAllowPermission = useCallback(() => {
    const api = getDaemonApi()
    const id = session?.permission?.id
    if (api && id) {
      void api.respondPermission(id, 'allow_once')
      return
    }
    playScript(allowScript())
  }, [playScript, session])

  const handleDenyPermission = useCallback(() => {
    const api = getDaemonApi()
    const id = session?.permission?.id
    if (api && id) {
      void api.respondPermission(id, 'deny_once')
      return
    }
    playScript(denyScript())
  }, [playScript, session])

  const handleRetry = useCallback(() => {
    setCollection(prev => dispatchEvent(prev, { type: 'run.reset' }))
  }, [])

  // ---- Workspace（D4.4） ----
  const applyWorkspace = useCallback((ws: WorkspaceRef) => {
    setUi(prev => selectWorkspace(prev, ws))
    setCollection(prev => setTabWorkspace(prev, prev.activeTabId, ws))
    const desktop = getDesktopApi()
    if (desktop) void desktop.persistWorkspace(ws)
  }, [setUi, setCollection])

  const handleOpenWorkspace = useCallback(async () => {
    const desktop = getDesktopApi()
    if (!desktop) return
    const path = await desktop.chooseWorkspace()
    if (!path) return
    const ref = (await desktop.getWorkspaceGitInfo(path)) as WorkspaceRef
    applyWorkspace(ref)
  }, [applyWorkspace])

  const handleUseDefaultWorkspace = useCallback(() => {
    setUi(prev => clearWorkspace(prev))
    setCollection(prev => ({
      ...prev,
      tabs: prev.tabs.map(t => t.id === prev.activeTabId ? { ...t, workspace: undefined } : t),
    }))
  }, [setUi, setCollection])

  // ---- UI ----
  const handleToggleSidebar = useCallback(() => setUi(prev => toggleSidebar(prev)), [])
  const handleCloseSidebar = useCallback(() => setUi(prev => ({ ...prev, sidebarOpen: false })), [])
  const handleModelChange = useCallback((id: string) => setUi(prev => setCurrentModel(prev, id)), [])
  const handleSelectWorkspace = useCallback((ws: WorkspaceRef) => applyWorkspace(ws), [applyWorkspace])
  const handleOpenSettings = useCallback(() => {
    setUi(prev => ({ ...prev, openPopover: 'settings', sidebarOpen: false }))
  }, [])
  const handleCloseSettings = useCallback(() => setUi(prev => setPopover(prev, 'none')), [])

  const handleAddChip = useCallback(() => {
    setUi(prev => {
      const chip = nextMockChip(prev, () => makeId('chip'))
      return chip ? addContextChip(prev, chip) : prev
    })
  }, [])

  const handleRemoveChip = useCallback((id: string) => {
    setUi(prev => removeContextChip(prev, id))
  }, [])

  // ---- 连接状态 ----
  const setConnection = useCallback((state: ConnectionState) => {
    setUi(prev => ({ ...prev, connection: state }))
  }, [])

  const handleStartService = useCallback(() => {
    const api = getDaemonApi()
    if (api) {
      setConnection('connecting')
      api.start()
        .then((status) => setConnection(daemonStatusToConnection(status)))
        .catch(() => setConnection('error'))
      return
    }
    setConnection('connecting')
    setTimeout(() => setConnection('connected'), 800)
  }, [setConnection])

  const handleRetryConnection = useCallback(() => {
    const api = getDaemonApi()
    if (api) {
      setConnection('connecting')
      api.start()
        .then((status) => setConnection(daemonStatusToConnection(status)))
        .catch(() => setConnection('error'))
      return
    }
    setConnection('connecting')
    setTimeout(() => setConnection('connected'), 600)
  }, [setConnection])

  // ---- D3/D4：真实 daemon + desktop 接入 ----
  useEffect(() => {
    const api = getDaemonApi()
    if (!api) return

    const offEvent = api.onEvent((payload) => {
      const event = payload.event as MockEvent
      setCollection((prev) => {
        const targetTab = resolveTargetTab(prev, payload.session_id, payload.run_id, runToTab.current)
        return dispatchToTab(prev, targetTab, event)
      })
    })

    setConnection('connecting')
    api.start()
      .then((status) => setConnection(daemonStatusToConnection(status)))
      .catch(() => setConnection('error'))

    return () => offEvent()
  }, [setCollection, setConnection])

  // ---- D4.1 / D4.2：拉取真实模型配置 + 历史会话摘要 ----
  useEffect(() => {
    const desktop = getDesktopApi()
    if (desktop) {
      desktop.getConfig()
        .then((cfg) => {
          setUi(prev => {
            const models = cfg.models.map((m): ModelOption => ({
              id: m.id, provider: m.provider, name: m.label,
              available: m.available, isDefault: m.isDefault,
            }))
            const defaultId = cfg.models.find(m => m.isDefault)?.id ?? prev.currentModel
            return {
              ...prev,
              availableModels: cfg.models,
              currentModel: models.some(m => m.id === defaultId) ? defaultId : prev.currentModel,
              currentWorkspace: cfg.lastWorkspace,
              recentWorkspaces: cfg.recentWorkspaces,
              daemonHost: cfg.daemonHost,
              daemonPort: cfg.daemonPort,
            }
          })
        })
        .catch(() => undefined)
    } else {
      // mock 兜底：沿用 mock 模型与最近会话
      setUi(prev => setAvailableModels(prev, mockAvailableModels))
    }

    const api = getDaemonApi()
    if (api) {
      setUi(prev => setHistoryState(prev, 'loading'))
      api.listSessions()
        .then((res: { sessions: { session_id: string; title: string; status: string; updated_at: string }[] }) => {
          setUi(prev => setRecentSessions(prev, res.sessions))
        })
        .catch(() => setUi(prev => setHistoryState(prev, 'failed')))
    } else {
      setUi(prev => setRecentSessions(prev, mockRecentSessions))
    }
  }, [setUi])

  // ---- 演示场景（仅 mock 模式） ----
  const loadScenario = useCallback((scenario: Parameters<typeof buildScenario>[0]) => {
    clearTimers()
    if (scenario === 'disconnected') {
      setConnection('disconnected')
      return
    }
    setConnection('connected')
    setCollection(prev => replaceActiveSession(
      prev,
      buildScenario(scenario, prev.activeTabId),
      tabStatusForScenario(scenario),
    ))
  }, [clearTimers, setConnection])

  const handleLoadFailedTab = useCallback(() => {
    const id = `failed-${Date.now()}`
    setCollection(prev => addSession(prev, failedSession(id), 'failed'))
    setUi(prev => ({ ...prev, sidebarOpen: false }))
  }, [])

  useEffect(() => {
    if (getDaemonApi()) return
    const m = window.location.hash.match(/scenario=([a-z]+)/)
    if (!m) return
    const known = ['empty', 'chat', 'running', 'permission', 'completed', 'failed', 'disconnected'] as const
    const name = (known as readonly string[]).includes(m[1]) ? (m[1] as typeof known[number]) : undefined
    if (name) loadScenario(name)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // ---- 键盘 ----
  useEffect(() => {
    const daemonActive = !!getDaemonApi()
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setUi(prev => handleEscape(prev))
        return
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'n') {
        e.preventDefault()
        handleNewSession()
        return
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'w') {
        e.preventDefault()
        handleCloseTab(collection.activeTabId)
        return
      }
      if (e.ctrlKey && !e.shiftKey && !e.altKey && !daemonActive) {
        const order = ['empty', 'chat', 'running', 'permission', 'completed', 'failed', 'disconnected'] as const
        const idx = Number(e.code.replace('Digit', '')) - 1
        if (Number.isInteger(idx) && idx >= 0 && idx < order.length) {
          e.preventDefault()
          loadScenario(order[idx])
        }
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [handleNewSession, handleCloseTab, collection.activeTabId, loadScenario])

  // 首页 / 会话页只展示真实可用（available=true）的模型
  const visibleModels: ModelOption[] = ui.availableModels
    .filter(m => m.available)
    .map(m => ({ id: m.id, provider: m.provider, name: m.label, available: m.available, isDefault: m.isDefault }))

  return (
    <div className="app-shell">
      <TitleBar
        tabs={collection.tabs}
        activeTabId={collection.activeTabId}
        onNewSession={handleNewSession}
        onCloseTab={handleCloseTab}
        onSelectTab={handleSelectTab}
        onToggleSidebar={handleToggleSidebar}
      />

      <SidebarDrawer
        open={ui.sidebarOpen}
        onClose={handleCloseSidebar}
        onNewSession={handleNewSession}
        recentSessions={ui.recentSessions}
        historyState={ui.historyState}
        resumingId={resumingId}
        onResume={handleResume}
        onOpenSettings={handleOpenSettings}
        onLoadFailed={handleLoadFailedTab}
        onLoadDisconnected={() => setConnection('disconnected')}
      />

      <main className="app-main">
        {isEmpty ? (
          <NewSessionHome
            workspace={ui.currentWorkspace}
            currentModel={ui.currentModel}
            models={visibleModels}
            contextChips={ui.contextChips}
            disabled={disconnected}
            onModelChange={handleModelChange}
            onSend={handleSend}
            onAddChip={handleAddChip}
            onRemoveChip={handleRemoveChip}
            onAddApi={handleOpenSettings}
          />
        ) : session ? (
          <SessionWorkspace
            session={session}
            currentModel={ui.currentModel}
            models={visibleModels}
            workspace={ui.currentWorkspace}
            recentWorkspaces={ui.recentWorkspaces}
            contextChips={ui.contextChips}
            disabled={disconnected}
            onModelChange={handleModelChange}
            onSend={handleSend}
            onStop={handleStop}
            onAllowPermission={handleAllowPermission}
            onDenyPermission={handleDenyPermission}
            onRetry={handleRetry}
            onSelectWorkspace={handleSelectWorkspace}
            onOpenWorkspace={handleOpenWorkspace}
            onUseDefaultWorkspace={handleUseDefaultWorkspace}
            onAddChip={handleAddChip}
            onRemoveChip={handleRemoveChip}
            onAddApi={handleOpenSettings}
          />
        ) : null}
      </main>

      {ui.openPopover === 'settings' && (
        <SettingsPanel
          models={ui.availableModels}
          currentModel={ui.currentModel}
          daemonHost={ui.daemonHost}
          daemonPort={ui.daemonPort}
          onClose={handleCloseSettings}
          onSaved={() => {
            const desktop = getDesktopApi()
            if (!desktop) return
            // 新增 / 编辑 / 删除模型后立刻刷新，保证首页与会话页的模型选择同步
            desktop.getConfig().then((cfg) => {
              setUi(prev => {
                const models = cfg.models
                const defaultId = models.find(m => m.isDefault)?.id
                const stillValid = models.some(m => m.id === prev.currentModel)
                return {
                  ...prev,
                  availableModels: models,
                  // 当前选中的模型被删掉时回退到默认模型，避免显示一个不存在的模型
                  currentModel: stillValid ? prev.currentModel : (defaultId ?? prev.currentModel),
                }
              })
            }).catch(() => undefined)
          }}
        />
      )}

      <StatusBar
        connection={ui.connection}
        running={running}
        onStartService={handleStartService}
        onRetry={handleRetryConnection}
      />
    </div>
  )
}
