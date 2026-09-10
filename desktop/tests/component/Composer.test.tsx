import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { Composer } from '@renderer/components/Composer'
import { mockModels, mockCurrentModel } from '@renderer/mocks/mockData'

function renderComposer(props: Partial<Parameters<typeof Composer>[0]> = {}) {
  const onSend = vi.fn()
  const onStop = vi.fn()
  const onAddChip = vi.fn()
  const utils = render(
    <Composer
      currentModel={mockCurrentModel}
      models={mockModels}
      onSend={onSend}
      onStop={onStop}
      onAddChip={onAddChip}
      {...props}
    />
  )
  return { ...utils, onSend, onStop, onAddChip }
}

const input = () => screen.getByTestId('composer-input') as HTMLTextAreaElement

describe('Composer', () => {
  it('空输入时发送按钮 disabled', () => {
    renderComposer()
    expect(screen.getByTestId('send-button')).toBeDisabled()
  })

  it('有输入后发送按钮可用；点击后清空输入并回调', () => {
    const { onSend } = renderComposer()
    fireEvent.change(input(), { target: { value: '修复 Session 恢复逻辑' } })
    expect(screen.getByTestId('send-button')).toBeEnabled()

    fireEvent.click(screen.getByTestId('send-button'))
    expect(onSend).toHaveBeenCalledWith('修复 Session 恢复逻辑')
    expect(input().value).toBe('')
  })

  it('Enter 发送，Shift+Enter 不发送', () => {
    const { onSend } = renderComposer()
    fireEvent.change(input(), { target: { value: 'hello' } })

    fireEvent.keyDown(input(), { key: 'Enter', shiftKey: true })
    expect(onSend).not.toHaveBeenCalled()

    fireEvent.keyDown(input(), { key: 'Enter' })
    expect(onSend).toHaveBeenCalledWith('hello')
  })

  it('纯空白内容不发送', () => {
    const { onSend } = renderComposer()
    fireEvent.change(input(), { target: { value: '   ' } })
    fireEvent.keyDown(input(), { key: 'Enter' })
    expect(onSend).not.toHaveBeenCalled()
  })

  it('running 时显示 Stop 而非 Send，且输入不触发发送', () => {
    const { onSend, onStop } = renderComposer({ runState: 'running' })
    expect(screen.queryByTestId('send-button')).toBeNull()
    const stop = screen.getByTestId('stop-button')
    fireEvent.click(stop)
    expect(onStop).toHaveBeenCalled()

    fireEvent.change(input(), { target: { value: 'x' } })
    fireEvent.keyDown(input(), { key: 'Enter' })
    expect(onSend).not.toHaveBeenCalled()
  })

  it('awaiting_permission 同样视为运行中', () => {
    renderComposer({ runState: 'awaiting_permission' })
    expect(screen.getByTestId('stop-button')).toBeInTheDocument()
  })

  it('disconnected 时输入框禁用', () => {
    renderComposer({ disabled: true })
    expect(input()).toBeDisabled()
    expect(input().placeholder).toBe('Agent 服务未启动')
  })

  it('+ 按钮触发添加上下文 chip', () => {
    const { onAddChip } = renderComposer()
    fireEvent.click(screen.getByTestId('add-chip'))
    expect(onAddChip).toHaveBeenCalled()
  })

  it('输入时 textarea 自动增高且不超过 200px', () => {
    renderComposer()
    const ta = input()
    Object.defineProperty(ta, 'scrollHeight', { value: 900, configurable: true })
    fireEvent.change(ta, { target: { value: 'a'.repeat(500) } })
    expect(ta.style.height).toBe('200px')
  })
})
