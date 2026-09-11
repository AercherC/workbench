"""
文本文件写入工具。

职责：允许 Agent 在权限控制下创建或整体覆盖工作目录内的文本文件。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：校验路径与内容参数，按需创建父目录，UTF-8 覆写文件并返回写入字节数。
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.workspace import resolve_tool_path


class WriteFileParams(BaseModel):
    """校验文件写入工具的路径与内容参数。"""

    model_config = ConfigDict(extra="ignore")
    path: str
    content: str


class WriteFileTool(BaseTool):
    """创建或整体覆盖一个文本文件。"""

    params_model = WriteFileParams
    name = "write_file"
    description = (
        "Write text to a file, creating it if needed and overwriting it if it exists. "
        "Parent directories are created automatically. "
        "Always pass the full file content — this replaces the whole file."
    )
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Path of the file to write, relative or absolute.",
            },
            "content": {
                "type": "string",
                "description": "Full text content to write to the file.",
            },
        },
        "required": ["path", "content"],
    }

    # workspace 为会话绑定的路径解析根；None 表示维持 daemon cwd 的既有语义
    def __init__(self, workspace: Path | None = None) -> None:
        self._workspace = workspace

    # 覆写目标文件；目录、权限或编码异常时返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = WriteFileParams.model_validate(params)
        path = resolve_tool_path(p.path, self._workspace)

        if path.is_dir():
            return ToolResult(
                content=f"not a file (directory): {path}", is_error=True, error_type="runtime_error"
            )

        try:
            if path.parent and not path.parent.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(p.content, encoding="utf-8")
            written = len(p.content.encode("utf-8"))
        except OSError as exc:
            return ToolResult(content=str(exc), is_error=True, error_type="runtime_error")

        return ToolResult(content=f"wrote {written} bytes to {path}")
