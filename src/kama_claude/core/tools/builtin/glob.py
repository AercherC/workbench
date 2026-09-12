"""
文件名模式匹配工具。

职责：按 glob 模式在工作目录内检索文件路径，只返回命中清单不读内容，
支撑"先检索、后读取"的上下文经济（命中清单也是 edit old_string 的定位原料）。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：解析基准目录 → pathlib.glob 递归匹配 → 排序截断为确定性清单。
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.gitignore import GitIgnoreFilter
from kama_claude.core.tools.workspace import resolve_tool_path

_MAX_RESULTS = 200


class GlobParams(BaseModel):
    """校验 glob 工具的模式与基准目录参数。"""

    model_config = ConfigDict(extra="ignore")
    pattern: str
    path: str = "."


class GlobTool(BaseTool):
    """按 glob 模式列出匹配的文件路径。"""

    params_model = GlobParams
    name = "glob"
    description = (
        "Find files matching a glob pattern (e.g. '**/*.py'). "
        "Supports recursive matching with '**'. Returns up to 200 sorted paths "
        "relative to the search root. Pure listing — use read_file to inspect content."
    )
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": "Glob pattern, e.g. '**/*.py' or 'src/*.md'.",
            },
            "path": {
                "type": "string",
                "description": "Base directory to search from (default: workspace root).",
            },
        },
        "required": ["pattern"],
    }

    # workspace 为路径解析根；None 表示维持 daemon cwd 的既有语义
    def __init__(self, workspace: Path | None = None) -> None:
        self._workspace = workspace

    # .gitignore 作用域根：绑定 workspace 时以其为根，否则 daemon cwd
    @property
    def _ignore_root(self) -> Path:
        return self._workspace if self._workspace is not None else Path.cwd()

    # 递归匹配并列出文件；基准目录不存在或模式非法时返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = GlobParams.model_validate(params)
        base = resolve_tool_path(p.path, self._workspace)
        if not base.is_dir():
            return ToolResult(
                content=f"not a directory: {base}", is_error=True, error_type="runtime_error"
            )

        ignore = GitIgnoreFilter(self._ignore_root)
        try:
            matches = sorted(
                path for path in base.glob(p.pattern)
                if path.is_file() and not ignore.is_ignored_file(path)
            )
        except (OSError, ValueError) as exc:
            # ValueError：Windows 上含非法通配字符的 pattern（如 "a|b"）在 glob 内抛出
            return ToolResult(
                content=f"glob failed: {exc}", is_error=True, error_type="runtime_error"
            )

        if not matches:
            return ToolResult(content=f"no files match pattern {p.pattern!r} under {base}")

        lines = [path.relative_to(base).as_posix() for path in matches[:_MAX_RESULTS]]
        if len(matches) > _MAX_RESULTS:
            lines.append(
                f"... and {len(matches) - _MAX_RESULTS} more; refine the pattern to narrow down."
            )
        return ToolResult(content="\n".join(lines))


__all__ = ["GlobTool"]
