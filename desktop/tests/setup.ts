import { afterEach, vi } from 'vitest'
import { cleanup } from '@testing-library/react'
import '@testing-library/jest-dom/vitest'

/**
 * jsdom 里没有 Electron preload 注入的 windowApi。
 * D2 的窗口交互不在测试范围内，这里补一个 no-op bridge，
 * 让 WindowControls 等 shell 组件能在 DOM 环境下挂载。
 * 注意：node 环境（如 tests/main/*）没有 window 全局，需要跳过。
 */
if (typeof window !== 'undefined') {
  const windowApiStub = {
    minimize: vi.fn(),
    maximizeToggle: vi.fn(),
    close: vi.fn(),
    isMaximized: vi.fn().mockResolvedValue(false),
    onMaximizedChange: vi.fn().mockReturnValue(() => {})
  }

  Object.defineProperty(window, 'windowApi', {
    value: windowApiStub,
    writable: true
  })
}

afterEach(() => {
  if (typeof cleanup === 'function') cleanup()
  vi.clearAllMocks()
})

