"""
文本文件读取工具。

职责：允许 Agent 在只读前提下读取工作目录内的文本文件内容。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：校验路径参数，检查存在性与体积，解码文本并处理二进制或异常为 ToolResult。
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.file_state import FileStateRegistry
from kama_claude.core.tools.workspace import resolve_tool_path

_MAX_BYTES = 10 * 1024 * 1024      # 10 MB：分页读取下放宽的体积上限
_DEFAULT_LIMIT = 2000              # 默认单次返回行数（CC 对齐）
_MAX_LINE_CHARS = 2000             # 单行截断长度（CC 对齐）


class ReadFileParams(BaseModel):
    """校验文件读取工具的路径与分页参数。"""

    model_config = ConfigDict(extra="ignore")
    path: str
    # 1-based 起始行（CC 对齐）；默认从头读
    offset: int = Field(default=1, ge=1)
    # 最多返回行数；默认 2000 行足够大多数源文件，超长文件靠翻页
    limit: int = Field(default=_DEFAULT_LIMIT, ge=1, le=_DEFAULT_LIMIT)


class ReadFileTool(BaseTool):
    """分页读取一个文本文件并返回带行号的内容。"""

    params_model = ReadFileParams
    name = "read_file"
    description = (
        "Read a UTF-8 text file with cat -n style line numbers. "
        "Returns up to `limit` lines (default 2000) starting at 1-based `offset`. "
        "Relative paths resolve against the session workspace when bound, "
        "otherwise the daemon working directory. "
        "For long files, read further pages with offset/limit instead of "
        "re-reading the whole file."
    )
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Path of the file to read, relative or absolute.",
            },
            "offset": {
                "type": "integer",
                "description": "1-based line number to start reading from (default 1).",
            },
            "limit": {
                "type": "integer",
                "description": "Maximum number of lines to return (default 2000).",
            },
        },
        "required": ["path"],
    }

    # workspace 为路径解析根；file_state 为 run 级读状态注册表（None 时零行为差异）
    def __init__(
        self,
        workspace: Path | None = None,
        file_state: FileStateRegistry | None = None,
    ) -> None:
        self._workspace = workspace
        self._file_state = file_state

    # 分页读取文件文本（行号前缀 + 单行截断）；不存在、目录、过大或二进制时返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = ReadFileParams.model_validate(params)
        path = resolve_tool_path(p.path, self._workspace)

        if not path.exists():
            return ToolResult(
                content=f"file not found: {path}", is_error=True, error_type="runtime_error"
            )
        if path.is_dir():
            return ToolResult(
                content=f"not a file (directory): {path}", is_error=True, error_type="runtime_error"
            )

        try:
            size = path.stat().st_size
            if size > _MAX_BYTES:
                return ToolResult(
                    content=f"file too large: {size} bytes (limit {_MAX_BYTES})",
                    is_error=True,
                    error_type="runtime_error",
                )
            data = path.read_bytes()
        except OSError as exc:
            return ToolResult(content=str(exc), is_error=True, error_type="runtime_error")

        if b"\x00" in data[:4096]:
            return ToolResult(
                content=f"binary file, refusing to decode as text: {path}",
                is_error=True,
                error_type="runtime_error",
            )

        if self._file_state is not None:
            self._file_state.record(path)

        text = data.decode("utf-8", errors="replace")
        if not text:
            return ToolResult(content="[empty file]")
        lines = text.splitlines()
        total = len(lines)
        start = min(p.offset, total + 1)
        page = lines[start - 1 : start - 1 + p.limit]
        if not page:
            return ToolResult(
                content=f"[no content: file has {total} lines; offset {p.offset} is past EOF]"
            )
        out = [
            f"{lineno:>6}\t{line[:_MAX_LINE_CHARS]}…[line truncated]"
            if len(line) > _MAX_LINE_CHARS
            else f"{lineno:>6}\t{line}"
            for lineno, line in enumerate(page, start)
        ]
        end = start - 1 + len(page)
        if end < total:
            out.append(
                f"[showing lines {start}-{end} of {total}; "
                f"continue with offset={end + 1}]"
            )
        return ToolResult(content="\n".join(out))
