"""
文本文件写入工具。

职责：允许 Agent 在权限控制下创建或整体覆盖工作目录内的文本文件。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：校验路径与内容参数，按需创建父目录，UTF-8 覆写文件并返回写入字节数。
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from kama_claude.core.tools.base import BaseTool, ToolPreflightResult, ToolResult
from kama_claude.core.tools.file_state import NEVER_READ, STALE, FileStateRegistry
from kama_claude.core.tools.workspace import resolve_structured_write_path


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

    # workspace 为路径解析根；file_state 为 run 级读状态注册表（None 时零行为差异）
    def __init__(
        self,
        workspace: Path | None = None,
        file_state: FileStateRegistry | None = None,
    ) -> None:
        self._workspace = workspace
        self._file_state = file_state

    # 在权限审批前拒绝绑定 workspace 外的结构化写入目标
    def preflight(self, params: dict[str, object]) -> ToolPreflightResult:
        p = WriteFileParams.model_validate(params)
        if resolve_structured_write_path(p.path, self._workspace) is None:
            return ToolPreflightResult(
                ok=False,
                content="structured writes must stay inside the session workspace",
                error_type="workspace_boundary",
            )
        return ToolPreflightResult()

    # 覆写目标文件；目录、读状态过期、权限或编码异常时返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = WriteFileParams.model_validate(params)
        path = resolve_structured_write_path(p.path, self._workspace)
        if path is None:
            return ToolResult(
                content="structured writes must stay inside the session workspace",
                is_error=True,
                error_type="workspace_boundary",
            )

        if path.is_dir():
            return ToolResult(
                content=f"not a file (directory): {path}", is_error=True, error_type="runtime_error"
            )

        # 乐观并发（write 无歧义空间，故严格于 edit 的折中口径）：覆盖既有文件前
        # 校验本 run 认知版本 —— 没读过不允许盲写，读过但磁盘已变必须重读
        if self._file_state is not None and path.exists():
            state = self._file_state.state(path)
            if state == NEVER_READ:
                return ToolResult(
                    content=(
                        "File has not been read yet. Read it first before writing to it, "
                        "or choose a different filename."
                    ),
                    is_error=True,
                    error_type="runtime_error",
                )
            if state == STALE:
                return ToolResult(
                    content=(
                        "File has been modified since read, either by the user or by a "
                        "process. Read it again before writing to it."
                    ),
                    is_error=True,
                    error_type="runtime_error",
                )

        try:
            if not path.parent.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
            # newline="" 禁止平台换行翻译：磁盘字节与模型给出的内容逐字节一致，
            # 否则 Windows 上 \n → \r\n 会让后续 edit 的精确匹配失效
            path.write_text(p.content, encoding="utf-8", newline="")
            written = len(p.content.encode("utf-8"))
        except OSError as exc:
            return ToolResult(content=str(exc), is_error=True, error_type="runtime_error")
        if self._file_state is not None:
            self._file_state.record(path)

        return ToolResult(content=f"wrote {written} bytes to {path}")
