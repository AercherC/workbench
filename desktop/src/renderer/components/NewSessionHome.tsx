import type { WorkspaceRef, ModelOption, ContextChipData } from '../mocks/types'
import { Composer } from './Composer'
import { ProjectStatus } from './ProjectStatus'
import './NewSessionHome.css'

interface NewSessionHomeProps {
  workspace: WorkspaceRef | null
  currentModel: string
  models: ModelOption[]
  contextChips?: ContextChipData[]
  disabled?: boolean
  onModelChange?: (modelId: string) => void
  onSend?: (content: string) => void
  onAddChip?: () => void
  onRemoveChip?: (id: string) => void
  /** D5：打开设置面板新增 API 配置 */
  onAddApi?: () => void
}

export function NewSessionHome({
  workspace, currentModel, models, contextChips = [], disabled = false,
  onModelChange, onSend, onAddChip, onRemoveChip, onAddApi
}: NewSessionHomeProps) {
  return (
    <div className="new-session-home">
      {/* 大号极细水印 */}
      <div className="home-watermark" aria-hidden="true">kamaclaude</div>

      {/* 中央内容列 */}
      <div className="home-center">
        <Composer
          currentModel={currentModel}
          models={models}
          contextChips={contextChips}
          disabled={disabled}
          onModelChange={onModelChange}
          onSend={onSend}
          onAddChip={onAddChip}
          onRemoveChip={onRemoveChip}
          onAddApi={onAddApi}
        />
        <ProjectStatus workspace={workspace} />
      </div>
    </div>
  )
}
