// D2 Mock 数据层 — 不连接真实 daemon，D3 替换为 KamaClient / DesktopConfig
import type { WorkspaceRef, AvailableModel, ModelOption, SessionSummary, SessionTab } from './types'

// 首页底部默认 workspace（mock；真实环境由 main configService 返回当前项目）
export const mockWorkspace: WorkspaceRef = {
  name: 'KamaClaude',
  path: 'd:/code/kamaclaude/KamaClaude-main',
  git: { branch: 'main', dirty: false }
}

// 可选 workspace 列表（mock）
export const mockWorkspaces: WorkspaceRef[] = [
  mockWorkspace,
  { name: 'EvidenceFlow', path: 'd:/code/evidenceflow', git: { branch: 'dev', dirty: true } }
]

// 可用模型列表（mock；真实环境由 DesktopConfig.availableModels 提供，首页只展示 available=true）
export const mockModels: ModelOption[] = [
  { id: 'claude-sonnet-4-6', provider: 'Anthropic', name: 'claude-sonnet-4-6', available: true, isDefault: true },
  { id: 'claude-haiku-4-5', provider: 'Anthropic', name: 'claude-haiku-4-5', available: true },
  { id: 'qwen3-235b', provider: 'Qwen', name: 'qwen3-235b-a22b', available: true },
  { id: 'gpt-5', provider: 'OpenAI', name: 'gpt-5', available: true }
]

export const mockCurrentModel = 'claude-sonnet-4-6'

// 统一配置层快照（mock 模式初始值）
export const mockAvailableModels: AvailableModel[] = mockModels.map(m => ({
  id: m.id,
  label: m.name,
  provider: m.provider,
  available: m.available ?? true,
  isDefault: m.isDefault ?? false
}))

// 初始 Tab
export const mockInitialTabs: SessionTab[] = [
  { id: 'draft-1', title: '新建会话', status: 'active', isDraft: true }
]

// 最近会话（mock，sidebar 兜底；真实环境由 daemon session.list 提供）
export const mockRecentSessions: SessionSummary[] = [
  { session_id: 'sess-001', title: '修复 Session 恢复逻辑', status: 'closed', updated_at: '2026-09-09T10:00:00Z' },
  { session_id: 'sess-002', title: '总结 README.md 主要章节', status: 'closed', updated_at: '2026-09-08T18:30:00Z' },
  { session_id: 'sess-003', title: '重构 PermissionManager', status: 'closed', updated_at: '2026-09-07T09:15:00Z' }
]

