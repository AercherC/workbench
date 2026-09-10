import type WindowApi from '../preload/index'
import type { DaemonApi, DesktopApi } from '../preload/index'

// renderer 中使用 window.windowApi / window.daemonApi / window.desktopApi 的类型声明
declare global {
  interface Window {
    windowApi: WindowApi
    daemonApi: DaemonApi
    desktopApi: DesktopApi
  }
}

export {}
