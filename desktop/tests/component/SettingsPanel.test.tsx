import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react'
import { SettingsPanel } from '@renderer/components/SettingsPanel'
import { mockAvailableModels } from '@renderer/mocks/mockData'

function makeFakeDesktop() {
  return {
    getConfig: vi.fn(),
    saveModel: vi.fn().mockResolvedValue({}),
    deleteModel: vi.fn().mockResolvedValue({}),
    setDefaultModel: vi.fn().mockResolvedValue({}),
    testConnection: vi.fn().mockResolvedValue({ ok: true, message: '可尝试发送消息验证。' }),
    chooseWorkspace: vi.fn(),
    getWorkspaceGitInfo: vi.fn(),
    persistWorkspace: vi.fn(),
    pickProjectRoot: vi.fn().mockResolvedValue(null),
    setProjectRoot: vi.fn().mockResolvedValue({ ok: true }),
    setDaemonPython: vi.fn().mockResolvedValue({ ok: true }),
    diagnoseDaemon: vi.fn().mockResolvedValue({
      command: 'python', args: ['-m', 'kama_claude.core.app'], cwd: 'C:/repo',
      projectRoot: 'C:/repo', pythonPath: 'C:/repo/.venv/Scripts/python.exe', venvDetected: true,
      pythonOk: true, pythonVersion: 'Python 3.12.2', importOk: true, importError: '',
      daemonStatus: 'ready', lastLog: '',
    }),
  }
}



let desktop: ReturnType<typeof makeFakeDesktop>

beforeEach(() => {
  desktop = makeFakeDesktop()
  ;(window as Window).desktopApi = desktop as unknown as Window['desktopApi']
})

afterEach(() => {
  // @ts-expect-error 清理
  window.desktopApi = undefined
})

/**
 * SettingsPanel 在 mount 时会异步拉 daemon 诊断并 setState，
 * 因此首次渲染要在 act 内完成，否则 React 会报 "update ... not wrapped in act(...)"。
 */
async function mountPanel() {
  await act(async () => {
    render(
      <SettingsPanel
        models={mockAvailableModels}
        currentModel="claude-sonnet-4-6"
        daemonHost="127.0.0.1"
        daemonPort={7437}
        onClose={vi.fn()}
        onSaved={vi.fn()}
      />
    )
  })
}

describe('SettingsPanel（D4.1 模型配置）', () => {
  it('渲染已配置模型列表，默认模型带「默认」标记', async () => {
    await mountPanel()
    const items = screen.getAllByTestId('settings-model')
    expect(items.length).toBe(mockAvailableModels.length)
    expect(screen.getByText('默认')).toBeInTheDocument()
  })

  it('API Key 输入框为 type=password（不明文回显）', async () => {
    await mountPanel()
    const key = screen.getByTestId('model-apikey') as HTMLInputElement
    expect(key).toHaveAttribute('type', 'password')
  })

  it('填入真实 Key 后，DOM 中不以明文文本出现该 Key', async () => {
    await mountPanel()
    const secret = 'sk-secret-ABCD1234'
    fireEvent.change(screen.getByTestId('model-apikey'), { target: { value: secret } })
    // 密码框的值存在，但不会被当作文案渲染出来
    expect(screen.queryByText(secret)).toBeNull()
  })

  it('Test Connection 把表单（含 Key）交给 desktopApi.testConnection', async () => {
    await mountPanel()
    fireEvent.change(screen.getByTestId('model-id'), { target: { value: 'gpt-5' } })
    fireEvent.change(screen.getByTestId('model-apikey'), { target: { value: 'sk-test-key' } })
    fireEvent.click(screen.getByTestId('model-test'))

    await waitFor(() => expect(desktop.testConnection).toHaveBeenCalled())
    const arg = desktop.testConnection.mock.calls[0][0] as { id: string; apiKey?: string }
    expect(arg.id).toBe('gpt-5')
    expect(arg.apiKey).toBe('sk-test-key')
  })

  it('保存需要 Model ID；保存后调用 desktopApi.saveModel', async () => {
    await mountPanel()
    fireEvent.change(screen.getByTestId('model-id'), { target: { value: 'gpt-5' } })
    fireEvent.click(screen.getByTestId('model-save'))
    await waitFor(() => expect(desktop.saveModel).toHaveBeenCalled())
    expect(desktop.saveModel.mock.calls[0][0]).toMatchObject({ id: 'gpt-5', isDefault: false })
  })

  it('高级区展示 daemon 地址', async () => {
    await mountPanel()
    expect(screen.getByText('127.0.0.1')).toBeInTheDocument()
    expect(screen.getByText('7437')).toBeInTheDocument()
  })
})

describe('SettingsPanel（D5 新增 / 编辑 / 删除 API 配置）', () => {
  it('表单默认处于「新增 API 配置」态', async () => {
    await mountPanel()
    expect(screen.getByTestId('form-title')).toHaveTextContent('新增 API 配置')
    expect(screen.getByTestId('model-id')).not.toBeDisabled()
  })

  it('新增成功后给出提示并通知父级刷新（模型会出现在首页选择里）', async () => {
    const onSaved = vi.fn()
    render(
      <SettingsPanel
        models={mockAvailableModels}
        currentModel="claude-sonnet-4-6"
        daemonHost="127.0.0.1"
        daemonPort={7437}
        onClose={vi.fn()}
        onSaved={onSaved}
      />
    )
    fireEvent.change(screen.getByTestId('model-id'), { target: { value: 'gpt-5' } })
    fireEvent.change(screen.getByTestId('model-apikey'), { target: { value: 'sk-new' } })
    fireEvent.click(screen.getByTestId('model-save'))

    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(screen.getByTestId('settings-notice')).toHaveTextContent('已新增「gpt-5」')
    // 保存后表单复位，便于继续新增下一个
    expect((screen.getByTestId('model-id') as HTMLInputElement).value).toBe('')
  })

  it('点击「编辑」把既有配置载入表单，且 Model ID 不可改、Key 留空表示保持原值', async () => {
    await mountPanel()
    fireEvent.click(screen.getAllByTestId('model-edit')[0])
    expect(screen.getByTestId('form-title')).toHaveTextContent('编辑 API 配置')
    expect((screen.getByTestId('model-id') as HTMLInputElement).value).toBe(mockAvailableModels[0].id)
    expect(screen.getByTestId('model-id')).toBeDisabled()
    expect((screen.getByTestId('model-apikey') as HTMLInputElement).value).toBe('')
    expect(screen.getByTestId('model-apikey')).toHaveAttribute('placeholder', '留空则保持原 Key 不变')

    fireEvent.click(screen.getByTestId('model-save'))
    await waitFor(() => expect(desktop.saveModel).toHaveBeenCalled())
    expect(desktop.saveModel.mock.calls[0][0]).toMatchObject({ id: mockAvailableModels[0].id })
    // 没输入 Key 时不传 apiKey（主进程会保留原 Key）
    expect(desktop.saveModel.mock.calls[0][0].apiKey).toBeUndefined()
  })

  it('删除是两步确认，第二次点击才真正调用 deleteModel', async () => {
    await mountPanel()
    const del = screen.getAllByTestId('model-delete')[0]
    fireEvent.click(del)
    expect(desktop.deleteModel).not.toHaveBeenCalled()
    expect(screen.getAllByTestId('model-delete')[0]).toHaveTextContent('确认删除')

    fireEvent.click(screen.getAllByTestId('model-delete')[0])
    await waitFor(() => expect(desktop.deleteModel).toHaveBeenCalledWith(mockAvailableModels[0].id))
  })

  it('没有任何模型时给出空态提示', () => {
    render(
      <SettingsPanel
        models={[]}
        currentModel="claude-sonnet-4-6"
        daemonHost="127.0.0.1"
        daemonPort={7437}
        onClose={vi.fn()}
        onSaved={vi.fn()}
      />
    )
    expect(screen.getByTestId('settings-model-empty')).toBeInTheDocument()
  })
})

describe('SettingsPanel（D5.1 Daemon 配置）', () => {
  it('展示诊断结果：状态 / 项目根 / Python（.venv 标注）', async () => {
    await mountPanel()
    expect(desktop.diagnoseDaemon).toHaveBeenCalled()
    const section = screen.getByTestId('daemon-section')
    expect(section).toHaveTextContent('ready')
    expect(section).toHaveTextContent('C:/repo')
    expect(section).toHaveTextContent('（.venv）')
    expect(section).toHaveTextContent('Python 3.12.2')
  })

  it('importOk=false 时显示 kama_claude 导入错误与错误态', async () => {
    desktop.diagnoseDaemon.mockResolvedValue({
      command: 'python', args: [], cwd: 'C:/repo', projectRoot: 'C:/repo',
      pythonPath: 'python', venvDetected: false, pythonOk: true, pythonVersion: 'Python 3.12.2',
      importOk: false, importError: "ModuleNotFoundError: No module named 'kama_claude'",
      daemonStatus: 'error', lastLog: '',
    })
    await mountPanel()
    expect(screen.getByTestId('import-error')).toBeInTheDocument()
    expect(screen.getByTestId('import-error')).toHaveTextContent('No module named')
    expect(screen.getByTestId('daemon-section')).toHaveTextContent('error')
    expect(screen.getByTestId('daemon-section')).toHaveTextContent('kama_claude 不可导入')
  })

  it('应用并重启：项目根传给 setProjectRoot；Python 留空则传 null 回退自动探测', async () => {
    await mountPanel()
    fireEvent.change(screen.getByTestId('project-root-input'), { target: { value: 'D:/repo' } })
    fireEvent.change(screen.getByTestId('daemon-python-input'), { target: { value: '' } })
    fireEvent.click(screen.getByTestId('daemon-save'))

    await waitFor(() => expect(desktop.setProjectRoot).toHaveBeenCalledWith('D:/repo'))
    expect(desktop.setDaemonPython).toHaveBeenCalledWith(null)
    // 保存后会自动延迟重拉诊断，等它落地，避免测试结束后仍有 setState
    await waitFor(() => expect(desktop.diagnoseDaemon).toHaveBeenCalledTimes(2), { timeout: 3000 })
  })

  it('「选择…」调用原生目录选择器并回填路径', async () => {
    desktop.pickProjectRoot.mockResolvedValue('D:/picked')
    await mountPanel()
    fireEvent.click(screen.getByTestId('project-root-pick'))
    await waitFor(() =>
      expect((screen.getByTestId('project-root-input') as HTMLInputElement).value).toBe('D:/picked')
    )
  })

  it('清空按钮把 Python 路径置空', async () => {
    await mountPanel()
    fireEvent.change(screen.getByTestId('daemon-python-input'), { target: { value: 'C:/py/python.exe' } })
    fireEvent.click(screen.getByTestId('daemon-python-clear'))
    expect((screen.getByTestId('daemon-python-input') as HTMLInputElement).value).toBe('')
  })
})
