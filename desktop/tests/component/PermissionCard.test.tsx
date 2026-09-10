import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { PermissionCard } from '@renderer/components/chat/PermissionCard'
import { samplePermission } from '@renderer/mocks/mockEvents'

describe('PermissionCard', () => {
  it('展示 Tool / Target / Reason', () => {
    render(<PermissionCard request={samplePermission} onAllow={vi.fn()} onDeny={vi.fn()} />)
    const card = screen.getByTestId('permission-card')
    expect(card).toHaveTextContent('需要权限')
    expect(card).toHaveTextContent('write_file')
    expect(card).toHaveTextContent('src/session/store.py')
    expect(card).toHaveTextContent('修改 Session 持久化逻辑')
  })

  it('点击「允许一次」回调 onAllow', () => {
    const onAllow = vi.fn()
    render(<PermissionCard request={samplePermission} onAllow={onAllow} onDeny={vi.fn()} />)
    fireEvent.click(screen.getByTestId('perm-allow'))
    expect(onAllow).toHaveBeenCalledTimes(1)
  })

  it('点击「拒绝」回调 onDeny', () => {
    const onDeny = vi.fn()
    render(<PermissionCard request={samplePermission} onAllow={vi.fn()} onDeny={onDeny} />)
    fireEvent.click(screen.getByTestId('perm-deny'))
    expect(onDeny).toHaveBeenCalledTimes(1)
  })

  it('V1 只有两个操作，不出现「当前会话允许」/「始终允许」', () => {
    render(<PermissionCard request={samplePermission} onAllow={vi.fn()} onDeny={vi.fn()} />)
    const card = screen.getByTestId('permission-card')
    expect(card.textContent).not.toContain('始终允许')
    expect(card.textContent).not.toContain('当前会话允许')
    expect(screen.getAllByRole('button')).toHaveLength(2)
  })

  it('Esc 不裁决权限', () => {
    const onAllow = vi.fn()
    const onDeny = vi.fn()
    render(<PermissionCard request={samplePermission} onAllow={onAllow} onDeny={onDeny} />)
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(onAllow).not.toHaveBeenCalled()
    expect(onDeny).not.toHaveBeenCalled()
    expect(screen.getByTestId('permission-card')).toBeInTheDocument()
  })
})
