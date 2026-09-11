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
from pathlib import Path

logger = logging.getLogger(__name__)


# 把会话里的 workspace 字符串规范化为存在的目录；无效时返回 None 并告警
def resolve_workspace(value: str | Path | None) -> Path | None:
    """校验并规范化 workspace；不是存在的目录时返回 None（回退 daemon cwd 语义）。"""
    if value is None:
        return None
    path = Path(value).expanduser()
    if not path.is_dir():
        logger.warning(
            "session workspace_path is not an existing directory; "
            "falling back to daemon cwd: %s",
            path,
        )
        return None
    return path


# 把工具入参解析成最终路径：绝对路径原样保留，相对路径以 workspace 为根
def resolve_tool_path(raw: str, workspace: Path | None) -> Path:
    """解析工具的路径参数；workspace 为 None 时保持 daemon cwd 的既有语义。"""
    path = Path(raw).expanduser()
    # 纯根形式（如 Windows 的 "/tmp"）不是 is_absolute 但也不该被拼进 workspace
    if workspace is None or path.is_absolute() or path.drive or path.root:
        return path
    return workspace / path
