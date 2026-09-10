import type { PermissionRequest } from '../../mocks/types'
import './chat.css'

interface PermissionCardProps {
  request: PermissionRequest
  onAllow: () => void
  onDeny: () => void
}

// 权限请求卡片 — 内联显示，V1 只保留 拒绝 / 允许一次
export function PermissionCard({ request, onAllow, onDeny }: PermissionCardProps) {
  return (
    <div className="permission-card">
      <div className="perm-header">
        <span className="perm-icon">
          <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
            <path d="M7 1.5L1.5 4v3c0 3 2.5 5.5 5.5 5.5s5.5-2.5 5.5-5.5V4L7 1.5z" stroke="currentColor" strokeWidth="1.2" strokeLinejoin="round"/>
            <path d="M7 6v3M7 10h.01" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round"/>
          </svg>
        </span>
        <span className="perm-title">需要权限</span>
      </div>
      <div className="perm-body">
        <div className="perm-desc">Agent 想执行：</div>
        <div className="perm-fields">
          <div className="perm-field">
            <span className="perm-label">Tool</span>
            <span className="perm-value mono">{request.tool}</span>
          </div>
          <div className="perm-field">
            <span className="perm-label">Target</span>
            <span className="perm-value mono">{request.target}</span>
          </div>
          <div className="perm-field">
            <span className="perm-label">Reason</span>
            <span className="perm-value">{request.reason}</span>
          </div>
        </div>
      </div>
      <div className="perm-actions">
        <button className="perm-btn deny" onClick={onDeny}>拒绝</button>
        <button className="perm-btn allow" onClick={onAllow}>允许一次</button>
      </div>
    </div>
  )
}

