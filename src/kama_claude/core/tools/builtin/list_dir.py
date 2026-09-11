"""
目录浏览工具。

职责：允许 Agent 以受深度限制的树状视图查看工作目录结构。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：校验路径与深度参数，广度优先遍历目录，跳过噪声项并输出缩进树。
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.workspace import resolve_tool_path

_MAX_DEPTH_LIMIT = 5
_DEFAULT_DEPTH = 2
_MAX_ENTRIES = 500
_SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", ".mypy_cache", ".pytest_cache"}


class ListDirParams(BaseModel):
    """校验目录浏览工具的路径与递归深度参数。"""

    model_config = ConfigDict(extra="ignore")
    path: str = "."
    max_depth: int = Field(default=_DEFAULT_DEPTH, ge=0, le=_MAX_DEPTH_LIMIT)


class ListDirTool(BaseTool):
    """以缩进树的形式列出一个目录的内容。"""

    params_model = ListDirParams
    name = "list_dir"
    description = (
        "List the contents of a directory as an indented tree. "
        "Use max_depth to control how deep to descend (0 = only the top level). "
        "Version-control and cache directories are skipped automatically."
    )
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": (
                    "Directory to list. Defaults to the session workspace when bound, "
                    "otherwise the daemon working directory."
                ),
            },
            "max_depth": {
                "type": "integer",
                "description": (
                    f"Recursion depth (default {_DEFAULT_DEPTH}, max {_MAX_DEPTH_LIMIT})."
                ),
            },
        },
        "required": [],
    }

    # workspace 为会话绑定的路径解析根；None 表示维持 daemon cwd 的既有语义
    def __init__(self, workspace: Path | None = None) -> None:
        self._workspace = workspace

    # 遍历目录并拼装缩进树；不存在或不可读时返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = ListDirParams.model_validate(params)
        root = resolve_tool_path(p.path, self._workspace)

        if not root.exists():
            return ToolResult(
                content=f"directory not found: {root}", is_error=True, error_type="runtime_error"
            )
        if not root.is_dir():
            return ToolResult(
                content=f"not a directory: {root}", is_error=True, error_type="runtime_error"
            )

        lines: list[str] = [f"{root}{'/' if root.name else ''}"]
        truncated = False
        try:
            truncated = self._walk(root, 0, p.max_depth, lines)
        except OSError as exc:
            return ToolResult(content=str(exc), is_error=True, error_type="runtime_error")

        if truncated:
            lines.append(f"... (truncated at {_MAX_ENTRIES} entries)")
        return ToolResult(content="\n".join(lines))

    # 深度优先遍历，命中深度或条目上限时提前返回 True 表示被截断
    def _walk(self, directory: Path, depth: int, max_depth: int, lines: list[str]) -> bool:
        if depth >= max_depth:
            return False
        try:
            children = sorted(directory.iterdir(), key=lambda x: (x.is_file(), x.name.lower()))
        except OSError:
            lines.append(f"{'  ' * (depth + 1)}[permission denied]")
            return False

        for child in children:
            if child.is_dir() and child.name in _SKIP_DIRS:
                continue
            if len(lines) >= _MAX_ENTRIES:
                return True
            indent = "  " * (depth + 1)
            if child.is_dir():
                lines.append(f"{indent}{child.name}/")
                if self._walk(child, depth + 1, max_depth, lines):
                    return True
            else:
                lines.append(f"{indent}{child.name}")
        return False
