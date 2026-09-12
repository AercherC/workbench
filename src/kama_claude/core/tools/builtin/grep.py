"""
内容正则检索工具。

职责：在工作目录内按正则检索文件内容，只返回命中行/命中文件，
避免为定位代码而整目录 read_file 撑爆上下文。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：编译正则 → 确定性遍历（跳过 .git/二进制/超大文件）→ 按输出模式汇总并截断。
"""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.gitignore import GitIgnoreFilter
from kama_claude.core.tools.workspace import resolve_tool_path

_MAX_FILE_BYTES = 1024 * 1024  # 1 MB：超过按二进制/巨型文件跳过
_MAX_RESULTS = 200


class GrepParams(BaseModel):
    """校验 grep 工具的正则、路径与输出模式参数。"""

    model_config = ConfigDict(extra="ignore")
    pattern: str
    path: str = "."
    glob: str = ""
    case_insensitive: bool = False
    output_mode: str = "files_with_matches"  # "files_with_matches" | "content"


class GrepTool(BaseTool):
    """按正则检索文件内容，返回命中文件清单或命中行。"""

    params_model = GrepParams
    name = "grep"
    description = (
        "Search file contents with a regular expression. "
        "output_mode 'files_with_matches' (default) lists matching files; "
        "'content' prints 'path:lineno: line' for each match. "
        "Optional glob filters filenames (e.g. '*.py'). Set case_insensitive=true to fold case."
    )
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": "Python regular expression to search for.",
            },
            "path": {
                "type": "string",
                "description": "File or directory to search (default: workspace root).",
            },
            "glob": {
                "type": "string",
                "description": "Optional filename filter, e.g. '*.py'.",
            },
            "case_insensitive": {
                "type": "boolean",
                "description": "Ignore case when matching.",
            },
            "output_mode": {
                "type": "string",
                "enum": ["files_with_matches", "content"],
                "description": "List matching files, or print each matching line.",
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

    # 编译正则并确定性遍历检索；非法正则/路径返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = GrepParams.model_validate(params)
        flags = re.IGNORECASE if p.case_insensitive else 0
        try:
            regex = re.compile(p.pattern, flags)
        except re.error as exc:
            return ToolResult(
                content=f"invalid regex: {exc}", is_error=True, error_type="runtime_error"
            )
        if p.output_mode not in ("files_with_matches", "content"):
            return ToolResult(
                content=f"unknown output_mode: {p.output_mode}",
                is_error=True,
                error_type="runtime_error",
            )

        base = resolve_tool_path(p.path, self._workspace)
        files = self._candidate_files(base)
        if files is None:
            return ToolResult(
                content=f"not a file or directory: {base}",
                is_error=True,
                error_type="runtime_error",
            )

        lines: list[str] = []
        matched_files: list[str] = []
        truncated = False
        for file in files:
            if p.glob and not fnmatch.fnmatch(file.name, p.glob):
                continue
            hits = self._search_file(file, regex)
            if hits is None:
                continue  # 二进制/超大/不可解码文件
            if not hits:
                continue
            rel = file.relative_to(base) if base.is_dir() else file
            matched_files.append(rel.as_posix())
            for lineno, line_text in hits:
                if len(lines) >= _MAX_RESULTS:
                    truncated = True
                    break
                lines.append(f"{rel.as_posix()}:{lineno}: {line_text}")
            if truncated:
                break
            if p.output_mode == "files_with_matches" and len(matched_files) >= _MAX_RESULTS:
                truncated = True
                break

        if p.output_mode == "content":
            if not lines:
                return ToolResult(content=f"no matches for pattern {p.pattern!r}")
            if truncated:
                lines.append(f"... results truncated at {_MAX_RESULTS} lines; refine the pattern.")
            return ToolResult(content="\n".join(lines))

        if not matched_files:
            return ToolResult(content=f"no matches for pattern {p.pattern!r}")
        out = matched_files[:_MAX_RESULTS]
        if truncated or len(matched_files) > _MAX_RESULTS:
            out.append(f"... results truncated at {_MAX_RESULTS} files; refine the pattern.")
        return ToolResult(content="\n".join(out))

    # 收集候选文件清单：目录时确定性遍历（.gitignore + 常驻剪枝表），单文件时返回单元素
    def _candidate_files(self, base: Path) -> list[Path] | None:
        if base.is_file():
            return [base]
        if not base.is_dir():
            return None
        ignore = GitIgnoreFilter(self._ignore_root)
        out: list[Path] = []
        for root, dirs, names in os.walk(base):
            dirs[:] = sorted(d for d in dirs if not ignore.skip_dir(Path(root), d))
            for name in sorted(names):
                p = Path(root) / name
                if not ignore.is_ignored_file(p):
                    out.append(p)
        return out

    # 检索单个文件；二进制/超大/不可解码返回 None，命中返回 (行号, 行文本) 列表
    @staticmethod
    def _search_file(path: Path, regex: re.Pattern[str]) -> list[tuple[int, str]] | None:
        try:
            if path.stat().st_size > _MAX_FILE_BYTES:
                return None
            data = path.read_bytes()
        except OSError:
            return None
        if b"\x00" in data[:4096]:
            return None
        text = data.decode("utf-8", errors="replace")
        hits: list[tuple[int, str]] = []
        for lineno, line_text in enumerate(text.splitlines(), 1):
            if regex.search(line_text):
                hits.append((lineno, line_text))
        return hits


__all__ = ["GrepTool"]
