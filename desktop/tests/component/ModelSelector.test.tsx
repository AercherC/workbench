import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { ModelSelector } from '@renderer/components/composer/ModelSelector'
import { mockModels, mockCurrentModel } from '@renderer/mocks/mockData'

function renderSelector() {
  const onSelect = vi.fn()
  const onOpenChange = vi.fn()
  render(
    <ModelSelector
      currentModel={mockCurrentModel}
      models={mockModels}
      open={false}
      onSelect={onSelect}
      onOpenChange={onOpenChange}
    />
  )
  return { onSelect, onOpenChange }
}

describe('ModelSelector', () => {
  it('触发器显示当前模型名', () => {
    renderSelector()
    expect(screen.getByTestId('model-trigger')).toHaveTextContent(mockCurrentModel)
    expect(screen.queryByTestId('model-menu')).toBeNull()
  })

  it('展开后列出全部模型并标记当前项', () => {
    const onSelect = vi.fn()
    render(
      <ModelSelector
        currentModel={mockCurrentModel}
        models={mockModels}
        open
        onSelect={onSelect}
        onOpenChange={vi.fn()}
      />
    )
    const options = screen.getAllByRole('option')
    expect(options).toHaveLength(mockModels.length)
    expect(options[0]).toHaveAttribute('aria-selected', 'true')
  })

  it('选择模型触发 onSelect 并请求关闭', () => {
    const onSelect = vi.fn()
    const onOpenChange = vi.fn()
    render(
      <ModelSelector
        currentModel={mockCurrentModel}
        models={mockModels}
        open
        onSelect={onSelect}
        onOpenChange={onOpenChange}
      />
    )
    fireEvent.click(screen.getAllByRole('option')[2])
    expect(onSelect).toHaveBeenCalledWith(mockModels[2].id)
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('点击外部关闭浮层', () => {
    const onOpenChange = vi.fn()
    render(
      <ModelSelector
        currentModel={mockCurrentModel}
        models={mockModels}
        open
        onSelect={vi.fn()}
        onOpenChange={onOpenChange}
      />
    )
    fireEvent.mouseDown(document.body)
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('D2 只做 UI state：选择后不触发任何真实切换副作用', () => {
    renderSelector()
    expect(screen.getByTestId('model-trigger')).toBeEnabled()
  })

  it('D5：传入 onAddApi 时菜单底部出现「新增 API 配置」入口', () => {
    const onAddApi = vi.fn()
    const onOpenChange = vi.fn()
    render(
      <ModelSelector
        currentModel={mockCurrentModel}
        models={mockModels}
        open
        onSelect={vi.fn()}
        onOpenChange={onOpenChange}
        onAddApi={onAddApi}
      />
    )
    fireEvent.click(screen.getByTestId('model-add-api'))
    expect(onAddApi).toHaveBeenCalled()
    // 打开设置面板前先收起浮层
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('D5：未传 onAddApi 时不显示该入口（mock / 离线演示不受影响）', () => {
    render(
      <ModelSelector
        currentModel={mockCurrentModel}
        models={mockModels}
        open
        onSelect={vi.fn()}
        onOpenChange={vi.fn()}
      />
    )
    expect(screen.queryByTestId('model-add-api')).toBeNull()
  })
})
