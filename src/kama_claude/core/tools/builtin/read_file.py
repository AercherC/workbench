"""
文本文件读取工具。

职责：允许 Agent 在只读前提下读取工作目录内的文本文件内容。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：校验路径参数，检查存在性与体积，解码文本并处理二进制或异常为 ToolResult。
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.workspace import resolve_tool_path

_MAX_BYTES = 256 * 1024  # 256 KB


class ReadFileParams(BaseModel):
    """校验文件读取工具的路径参数。"""

    model_config = ConfigDict(extra="ignore")
    path: str


class ReadFileTool(BaseTool):
    """读取一个文本文件并返回其内容。"""

    params_model = ReadFileParams
    name = "read_file"
    description = (
        "Read a UTF-8 text file and return its contents. "
        "Relative paths resolve against the session workspace when bound, "
        "otherwise the daemon working directory. "
        "Files larger than 256 KB are rejected — read a narrower file instead."
    )
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Path of the file to read, relative or absolute.",
            },
        },
        "required": ["path"],
    }

    # workspace 为会话绑定的路径解析根；None 表示维持 daemon cwd 的既有语义
    def __init__(self, workspace: Path | None = None) -> None:
        self._workspace = workspace

    # 读取文件文本；不存在、目录、过大或二进制时返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        path = resolve_tool_path(ReadFileParams.model_validate(params).path, self._workspace)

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

        text = data.decode("utf-8", errors="replace")
        return ToolResult(content=text if text else "[empty file]")
