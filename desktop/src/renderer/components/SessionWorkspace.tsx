import type { SessionState, ModelOption, WorkspaceRef, ContextChipData } from '../mocks/types'
import { ConversationView } from './chat/ConversationView'
import { Composer } from './Composer'
import { ProjectPicker } from './project/ProjectPicker'
import './SessionWorkspace.css'

interface SessionWorkspaceProps {
  session: SessionState
  currentModel: string
  models: ModelOption[]
  workspace: WorkspaceRef | null
  recentWorkspaces?: WorkspaceRef[]
  contextChips: ContextChipData[]
  disabled?: boolean
  onModelChange: (id: string) => void
  onSend: (content: string) => void
  onStop: () => void
  onAllowPermission: () => void
  onDenyPermission: () => void
  onRetry?: () => void
  onSelectWorkspace: (ws: WorkspaceRef) => void
  onOpenWorkspace: () => void
  onUseDefaultWorkspace: () => void
  onAddChip?: () => void
  onRemoveChip: (id: string) => void
  /** D5：打开设置面板新增 API 配置 */
  onAddApi?: () => void
}

// 非空会话工作区 — 对话流在上，Composer 固定底部
export function SessionWorkspace({
  session, currentModel, models, workspace, recentWorkspaces = [], contextChips,
  disabled = false, onModelChange, onSend, onStop, onAllowPermission, onDenyPermission,
  onRetry, onSelectWorkspace, onOpenWorkspace, onUseDefaultWorkspace, onAddChip, onRemoveChip,
  onAddApi
}: SessionWorkspaceProps) {
  return (
    <div className="session-workspace">
      <ConversationView
        session={session}
        onAllowPermission={onAllowPermission}
        onDenyPermission={onDenyPermission}
        onRetry={onRetry}
      />
      <div className="workspace-bottom">
        <div className="workspace-composer-wrap">
          <Composer
            currentModel={currentModel}
            models={models}
            runState={session.runState}
            disabled={disabled}
            contextChips={contextChips}
            onModelChange={onModelChange}
            onSend={onSend}
            onStop={onStop}
            onAddChip={onAddChip}
            onRemoveChip={onRemoveChip}
            onAddApi={onAddApi}
          />
          <div className="workspace-project">
            <ProjectPicker
              workspace={workspace}
              recent={recentWorkspaces}
              onSelect={onSelectWorkspace}
              onOpenFolder={onOpenWorkspace}
              onUseDefault={onUseDefaultWorkspace}
            />
          </div>
        </div>
      </div>
    </div>
  )
}
