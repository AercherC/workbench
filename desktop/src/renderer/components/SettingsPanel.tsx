import { useCallback, useEffect, useState } from 'react'
import type { AvailableModel } from '../mocks/types'
import { getDesktopApi } from '../api/daemonApi'
import './SettingsPanel.css'

interface SettingsPanelProps {
  models: AvailableModel[]
  currentModel: string
  daemonHost: string
  daemonPort: number
  onClose: () => void
  /** 保存后由父级重新拉取配置 */
  onSaved: () => void
}

interface DaemonDiagnose {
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
}

// Settings — D4.1 真实模型配置（Provider / API Base / API Key / Model ID / Default / Test）。
// D5：补齐「新增 / 编辑 / 删除」闭环，新增的 API 配置会立刻出现在首页与会话页的模型选择里。
//
// 安全约束：API Key 用 type=password，不在 UI 回显明文、不写 localStorage、不进日志；
// 编辑既有配置时留空表示「保持原 Key 不变」，不会被清空。
export function SettingsPanel({ models, currentModel, daemonHost, daemonPort, onClose, onSaved }: SettingsPanelProps) {
  const [provider, setProvider] = useState('OpenAI')
  const [apiBase, setApiBase] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [modelId, setModelId] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [isDefault, setIsDefault] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [testMsg, setTestMsg] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [pendingDelete, setPendingDelete] = useState<string | null>(null)
  const [diagnose, setDiagnose] = useState<DaemonDiagnose | null>(null)
  const [projectRootDraft, setProjectRootDraft] = useState<string>('')
  const [pythonDraft, setPythonDraft] = useState<string>('')

  const refreshDiagnose = useCallback(() => {
    const desktop = getDesktopApi()
    if (!desktop) return
    desktop.diagnoseDaemon().then((d) => {
      setDiagnose(d as unknown as DaemonDiagnose)
      // 草稿框总是显示"当前解析值"，方便用户直接微调
      setProjectRootDraft(d.projectRoot ?? '')
      setPythonDraft(d.pythonPath ?? '')
    }).catch(() => undefined)
  }, [])

  useEffect(() => { refreshDiagnose() }, [refreshDiagnose])

  const editing = editingId ? models.find(m => m.id === editingId) ?? null : null

  const resetForm = () => {
    setProvider('OpenAI')
    setApiBase('')
    setApiKey('')
    setModelId('')
    setDisplayName('')
    setIsDefault(false)
    setEditingId(null)
    setPendingDelete(null)
  }

  const startEdit = (m: AvailableModel) => {
    setEditingId(m.id)
    setProvider(m.provider || '')
    setApiBase(m.apiBase ?? '')
    setApiKey('') // 永不回显已存 Key
    setModelId(m.id)
    setDisplayName(m.label === m.id ? '' : m.label)
    setIsDefault(Boolean(m.isDefault))
    setTestMsg(null)
    setNotice(null)
    setPendingDelete(null)
  }

  const save = () => {
    const desktop = getDesktopApi()
    const id = modelId.trim()
    if (!desktop || !id) return
    const wasEditing = editingId
    setSaving(true)
    setNotice(null)
    desktop.saveModel({
      id,
      label: displayName.trim() || id,
      provider: provider.trim(),
      apiBase: apiBase.trim() || undefined,
      apiKey: apiKey.trim() || undefined,
      isDefault,
    })
      .then(() => {
        resetForm()
        setTestMsg(null)
        setNotice(wasEditing ? `已更新「${id}」` : `已新增「${id}」，可在模型选择里切换`)
        onSaved()
      })
      .catch(() => setNotice('保存失败'))
      .finally(() => setSaving(false))
  }

  const setDefault = (id: string) => {
    const desktop = getDesktopApi()
    if (!desktop) return
    desktop.setDefaultModel(id).then(() => { setNotice(`已把「${id}」设为默认模型`); onSaved() }).catch(() => undefined)
  }

  const remove = (id: string) => {
    const desktop = getDesktopApi()
    if (!desktop) return
    // 两步确认：第一次点击变成「确认删除」，避免误删
    if (pendingDelete !== id) {
      setPendingDelete(id)
      return
    }
    desktop.deleteModel(id)
      .then(() => {
        if (editingId === id) resetForm()
        setPendingDelete(null)
        setNotice(`已删除「${id}」`)
        onSaved()
      })
      .catch(() => setNotice('删除失败'))
  }

  const test = () => {
    const desktop = getDesktopApi()
    if (!desktop) return
    desktop.testConnection({
      id: modelId.trim() || currentModel,
      label: displayName.trim() || modelId.trim() || currentModel,
      provider: provider.trim(),
      apiKey: apiKey.trim() || undefined,
    }).then((r) => setTestMsg(r.message)).catch(() => setTestMsg('测试失败'))
  }

  return (
    <div className="settings-overlay" onClick={onClose} data-testid="settings-overlay">
      <aside
        className="settings-panel"
        onClick={e => e.stopPropagation()}
        aria-label="设置"
        data-testid="settings-panel"
      >
        <div className="settings-header">
          <span className="settings-title">设置</span>
          <button className="settings-close" onClick={onClose} aria-label="关闭">✕</button>
        </div>

        <div className="settings-body">
          {/* 模型 */}
          <section className="settings-section">
            <div className="settings-section-title">模型</div>

            <ul className="settings-model-list">
              {models.length === 0 && (
                <li className="settings-model-empty" data-testid="settings-model-empty">
                  还没有配置任何模型，用下面的表单新增一个 API 配置。
                </li>
              )}
              {models.map(m => (
                <li key={m.id} className="settings-model-item" data-testid="settings-model">
                  <div className="smi-info">
                    <span className="smi-name">{m.label}</span>
                    <span className="smi-provider">
                      {m.provider}
                      {m.apiBase ? ` · ${m.apiBase}` : ''}
                    </span>
                  </div>
                  <div className="smi-actions">
                    {m.isDefault
                      ? <span className="smi-default">默认</span>
                      : <button className="smi-action" data-testid="set-default" onClick={() => setDefault(m.id)}>设为默认</button>}
                    <button className="smi-action" data-testid="model-edit" onClick={() => startEdit(m)}>编辑</button>
                    <button
                      className={`smi-action ${pendingDelete === m.id ? 'danger' : ''}`}
                      data-testid="model-delete"
                      onClick={() => remove(m.id)}
                    >
                      {pendingDelete === m.id ? '确认删除' : '删除'}
                    </button>
                  </div>
                </li>
              ))}
            </ul>

            <div className="settings-form">
              <div className="settings-form-title" data-testid="form-title">
                {editing ? `编辑 API 配置 · ${editing.id}` : '新增 API 配置'}
              </div>
              <label className="settings-field">
                <span>Provider</span>
                <input data-testid="model-provider" value={provider} onChange={e => setProvider(e.target.value)} placeholder="OpenAI / Anthropic / ModelScope" />
              </label>
              <label className="settings-field">
                <span>API Base</span>
                <input data-testid="model-apibase" value={apiBase} onChange={e => setApiBase(e.target.value)} placeholder="可选，如 https://api.openai.com/v1" />
              </label>
              <label className="settings-field">
                <span>API Key</span>
                <input
                  type="password"
                  data-testid="model-apikey"
                  value={apiKey}
                  onChange={e => setApiKey(e.target.value)}
                  placeholder={editing ? '留空则保持原 Key 不变' : 'sk-••••••••（不明文回显）'}
                  autoComplete="off"
                />
              </label>
              <label className="settings-field">
                <span>Model ID</span>
                <input
                  data-testid="model-id"
                  value={modelId}
                  onChange={e => setModelId(e.target.value)}
                  placeholder="如 gpt-5 / claude-sonnet-4-6"
                  disabled={Boolean(editing)}
                />
              </label>
              <label className="settings-field">
                <span>Display Name</span>
                <input data-testid="model-display" value={displayName} onChange={e => setDisplayName(e.target.value)} placeholder="可选，界面显示名" />
              </label>
              <label className="settings-check">
                <input type="checkbox" data-testid="model-isdefault" checked={isDefault} onChange={e => setIsDefault(e.target.checked)} />
                <span>设为默认模型</span>
              </label>

              {testMsg && <div className="settings-test-msg" data-testid="test-msg">{testMsg}</div>}
              {notice && <div className="settings-notice" data-testid="settings-notice">{notice}</div>}

              <div className="settings-form-actions">
                {editing && (
                  <button className="settings-btn ghost" data-testid="model-cancel" onClick={resetForm}>取消编辑</button>
                )}
                <button className="settings-btn ghost" data-testid="model-test" onClick={test}>Test Connection</button>
                <button className="settings-btn" data-testid="model-save" onClick={save} disabled={saving || !modelId.trim()}>
                  {editing ? '保存修改' : '新增'}
                </button>
              </div>
            </div>
          </section>

          {/* Daemon（D5.1）— 配置项目根 + Python 路径，让 app 自己能拉起 daemon */}
          <section className="settings-section" data-testid="daemon-section">
            <div className="settings-section-title">Daemon</div>

            <div className="settings-kv">
              <span>状态</span>
              <span className={`mono ${diagnose?.daemonStatus === 'ready' ? 'good' : diagnose?.daemonStatus === 'error' ? 'bad' : ''}`}>
                {diagnose?.daemonStatus ?? '探测中…'}
                {diagnose?.importOk === false && ' · kama_claude 不可导入'}
              </span>
            </div>
            <div className="settings-kv">
              <span>项目根目录</span>
              <span className="mono">{diagnose?.projectRoot ?? '—'}</span>
            </div>
            <div className="settings-kv">
              <span>Python</span>
              <span className="mono">{diagnose?.pythonPath ?? '—'}{diagnose?.venvDetected ? '（.venv）' : ''}</span>
            </div>
            {diagnose?.pythonVersion && (
              <div className="settings-kv"><span>python -V</span><span className="mono">{diagnose.pythonVersion}</span></div>
            )}
            {!diagnose?.importOk && diagnose?.importError && (
              <div className="settings-notice bad" data-testid="import-error">{diagnose.importError}</div>
            )}

            <label className="settings-field">
              <span>项目根目录路径</span>
              <div className="settings-field-row">
                <input
                  data-testid="project-root-input"
                  value={projectRootDraft}
                  onChange={e => setProjectRootDraft(e.target.value)}
                  placeholder="留空则用应用内置探测到的路径"
                />
                <button
                  className="settings-btn ghost"
                  data-testid="project-root-pick"
                  onClick={async () => {
                    const desktop = getDesktopApi(); if (!desktop) return
                    const p = await desktop.pickProjectRoot()
                    if (p) setProjectRootDraft(p)
                  }}
                >选择…</button>
              </div>
            </label>
            <label className="settings-field">
              <span>Python 解释器（绝对路径，留空走自动探测）</span>
              <div className="settings-field-row">
                <input
                  data-testid="daemon-python-input"
                  value={pythonDraft}
                  onChange={e => setPythonDraft(e.target.value)}
                  placeholder="自动：项目根 / .venv → 系统 python"
                />
                <button
                  className="settings-btn ghost"
                  data-testid="daemon-python-clear"
                  onClick={() => setPythonDraft('')}
                >清空</button>
              </div>
            </label>
            <div className="settings-form-actions">
              <button
                className="settings-btn"
                data-testid="daemon-save"
                onClick={async () => {
                  const desktop = getDesktopApi(); if (!desktop) return
                  await desktop.setProjectRoot(projectRootDraft.trim() || null)
                  await desktop.setDaemonPython(pythonDraft.trim() || null)
                  setNotice('已保存 Daemon 配置，正在用新配置重启…')
                  setTimeout(refreshDiagnose, 600)
                }}
              >应用并重启</button>
              <button
                className="settings-btn ghost"
                data-testid="daemon-refresh"
                onClick={refreshDiagnose}
              >刷新诊断</button>
            </div>

            {diagnose?.lastLog && (
              <pre className="settings-log" data-testid="daemon-log">{diagnose.lastLog}</pre>
            )}
          </section>

          {/* 高级 */}
          <section className="settings-section">
            <div className="settings-section-title">高级</div>
            <div className="settings-kv">
              <span>Daemon Host</span><span className="mono">{daemonHost}</span>
            </div>
            <div className="settings-kv">
              <span>Daemon Port</span><span className="mono">{daemonPort}</span>
            </div>
          </section>
        </div>
      </aside>
    </div>
  )
}
