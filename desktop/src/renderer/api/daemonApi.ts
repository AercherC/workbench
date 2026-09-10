/**
 * renderer 端的 daemon 访问助手。
 *
 * 实际 RPC 由 preload 的 window.daemonApi 提供（类型见 src/preload/index.d.ts）。
 * 这里只做「安全获取 + 类型收窄 + 状态映射」，避免在 renderer 里到处写 `window.daemonApi`。
 *
 * 关键约束：window.daemonApi 仅在 Electron 运行时存在。vitest/jsdom 与离线 D2 演示中
 * 不存在，因此 getDaemonApi() 返回 null，调用方必须回退到 D2 的 mock 事件路径。
 */
import type { ConnectionState } from '../mocks/types'

/** 取 daemonApi；不存在（非 Electron / 离线）返回 null。 */
export function getDaemonApi(): Window['daemonApi'] | null {
  if (typeof window === 'undefined') return null
  return window.daemonApi ?? null
}

/** 当前是否运行在带 daemon 的 Electron 环境。 */
export function isDaemonAvailable(): boolean {
  return getDaemonApi() !== null
}

/** 取 desktopApi（配置层 + Workspace Picker）；非 Electron 环境返回 null。 */
export function getDesktopApi(): Window['desktopApi'] | null {
  if (typeof window === 'undefined') return null
  return window.desktopApi ?? null
}

/** daemon 就绪状态 → renderer 连接状态。 */
export function daemonStatusToConnection(status: string): ConnectionState {
  switch (status) {
    case 'ready':
      return 'connected'
    case 'starting':
      return 'connecting'
    case 'error':
      return 'error'
    default:
      return 'disconnected'
  }
}

