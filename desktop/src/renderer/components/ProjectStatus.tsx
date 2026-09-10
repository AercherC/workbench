import type { ProjectState } from '../mocks/types'
import './ProjectStatus.css'

interface ProjectStatusProps {
  project: ProjectState
}

// Composer 下方：项目 + Git 状态
export function ProjectStatus({ project }: ProjectStatusProps) {
  return (
    <div className="project-status">
      {/* 项目图标 */}
      <span className="ps-icon ps-project">
        <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
          <path d="M1.5 2.5h2.5l1 1.5h3.5v3.5H1.5z M1.5 4h7" stroke="currentColor" strokeWidth="0.9" strokeLinejoin="round"/>
        </svg>
      </span>
      <span className="ps-name">{project.name}</span>
      <span className="ps-sep">/</span>
      {/* Git 图标 */}
      <span className="ps-icon ps-git">
        <svg width="10" height="10" viewBox="0 0 10 10" fill="none">
          <circle cx="2" cy="2" r="0.9" stroke="currentColor" strokeWidth="0.8"/>
          <circle cx="2" cy="7" r="0.9" stroke="currentColor" strokeWidth="0.8"/>
          <circle cx="7" cy="4.5" r="0.9" stroke="currentColor" strokeWidth="0.8"/>
          <path d="M2 3v3M2 4.5h3.5" stroke="currentColor" strokeWidth="0.8"/>
        </svg>
      </span>
      {project.isDirty ? (
        <span className="ps-git-branch">未提交</span>
      ) : (
        <span className="ps-git-branch">无 Git</span>
      )}
    </div>
  )
}

