"""
workspace 路径解析辅助。

职责：为文件系统类工具提供统一的 workspace 语义 —— 相对路径以会话绑定的
      workspace 为根解析，绝对路径原样保留。
架构位置：位于工具能力层，供 builtin 工具与 runner 共用，不涉及权限判定。
主要流程：resolve_workspace 把会话里的字符串规范化为存在的目录；
          resolve_tool_path 把工具入参解析成最终要操作的路径。

设计不变量：
    workspace 为 None 时，行为与「从未引入 workspace」完全一致 ——
    相对路径按 daemon 进程 cwd 解析。这保证旧会话 / 未绑定 workspace 的
    调用方零行为变化，也保证桌面端在未选目录时不受影响。
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


class WorkspaceBindingError(ValueError):
    """显式 workspace 无法解析时使用的 fail-fast 错误。"""


@dataclass(frozen=True)
class ToolContext:
    """为同一次 run 固定工具看到的 workspace、bash cwd 和文件根。"""

    workspace_root: Path | None
    bash_cwd: Path | None
    file_tool_root: Path | None


# 在 Windows 上把 Git Bash 的 /d/path 受限映射为 D:/path；其他 POSIX 根路径保持原义
def _normalize_git_bash_path(value: str | Path) -> Path:
    """只识别 /<单字母盘符>/...，避免把 /tmp 等普通根路径误当成盘符。"""
    raw = os.fspath(value)
    if (
        os.name == "nt"
        and len(raw) >= 2
        and raw[0] == "/"
        and raw[1].isalpha()
        and (len(raw) == 2 or raw[2] == "/")
    ):
        return Path(f"{raw[1].upper()}:{raw[2:] or '/'}")
    return Path(raw)


# 把会话里的 workspace 字符串规范化为存在的目录；无效时返回 None 并告警
def resolve_workspace(value: str | Path | None) -> Path | None:
    """校验并规范化 workspace；不是存在的目录时返回 None（回退 daemon cwd 语义）。"""
    if value is None:
        return None
    path = _normalize_git_bash_path(value).expanduser()
    if not path.is_dir():
        logger.warning(
            "session workspace_path is not an existing directory; "
            "falling back to daemon cwd: %s",
            path,
        )
        return None
    # 统一解析根目录，后续权限边界判断才能正确处理符号链接与相对路径。
    return path.resolve()


# 严格解析显式 workspace；无效路径直接抛错，不允许静默回到 daemon cwd
def require_workspace(value: str | Path | None) -> Path | None:
    """把显式 workspace 解析为存在的绝对目录；None 仅表示兼容性的未绑定会话。"""
    if value is None:
        return None
    path = _normalize_git_bash_path(value).expanduser()
    if not path.is_absolute() and not path.drive and not path.root:
        raise WorkspaceBindingError(f"workspace_path must be absolute: {path}")
    if not path.is_dir():
        raise WorkspaceBindingError(
            f"workspace_path must be an existing directory: {path}"
        )
    return path.resolve()


# 解析 workspace 约束下的路径；符号链接最终落到 workspace 外时返回 None
def resolve_workspace_path(
    raw: str | Path,
    workspace: Path,
    *,
    base: Path | None = None,
) -> Path | None:
    """把路径解析到真实目标，并只返回 workspace 内的最终路径。"""
    root = workspace.resolve()
    candidate = _normalize_git_bash_path(raw).expanduser()
    if not candidate.is_absolute() and not candidate.drive and not candidate.root:
        candidate = (base or root) / candidate
    try:
        resolved = candidate.resolve(strict=False)
        if resolved == root or resolved.is_relative_to(root):
            return resolved
    except (OSError, RuntimeError, ValueError):
        return None
    return None


# 把工具入参解析成最终路径：绝对路径原样保留，相对路径以 workspace 为根
def resolve_tool_path(raw: str, workspace: Path | None) -> Path:
    """解析工具的路径参数；workspace 为 None 时保持 daemon cwd 的既有语义。"""
    path = _normalize_git_bash_path(raw).expanduser()
    # 纯根形式（如 Windows 的 "/tmp"）不是 is_absolute 但也不该被拼进 workspace
    if workspace is None or path.is_absolute() or path.drive or path.root:
        return path
    # 相对路径在 workspace 内时返回 canonical 结果，保证读状态与写工具使用同一键；
    # 越界相对路径仍保留原目标，读取工具的宽松语义由调用方决定。
    return resolve_workspace_path(path, workspace, base=workspace) or (workspace / path)


# 解析结构化写入目标；绑定 workspace 时只返回 canonical workspace 内路径
def resolve_structured_write_path(raw: str, workspace: Path | None) -> Path | None:
    """复用统一解析逻辑，拒绝符号链接或路径穿越后落到 workspace 外的目标。"""
    if workspace is None:
        return resolve_tool_path(raw, None)
    return resolve_workspace_path(raw, workspace, base=workspace)


# 在 Agent 启动前校验 Session、ExecutionContext 与所有工具使用同一个 workspace
def validate_workspace_binding(
    expected: Path | None,
    session: object | None,
    tool_context: ToolContext,
    *,
    execution_context: object | None = None,
) -> None:
    """校验 workspace 身份、bash 默认 cwd 和文件工具根，不一致时拒绝启动。"""
    expected_root = expected.resolve() if expected is not None else None
    if isinstance(session, (str, Path)):
        raw_session: str | Path | None = session
    elif session is None:
        raw_session = None
    else:
        raw_session = getattr(session, "workspace_path", None)
    session_root = require_workspace(raw_session) if raw_session is not None else None
    context_root = getattr(execution_context, "workspace_root", None)
    context_root = context_root.resolve() if context_root is not None else None
    actuals = {
        "session.workspace_path": session_root,
        "execution_context.workspace_root": context_root,
        "tool_context.workspace_root": tool_context.workspace_root,
        "bash.default_cwd": tool_context.bash_cwd,
        "file_tool.root": tool_context.file_tool_root,
    }
    mismatches = {
        name: value
        for name, value in actuals.items()
        if (value.resolve() if isinstance(value, Path) else value) != expected_root
    }
    if mismatches:
        details = ", ".join(f"{name}={value!s}" for name, value in mismatches.items())
        raise WorkspaceBindingError(
            f"workspace binding mismatch: expected={expected_root}; {details}"
        )
