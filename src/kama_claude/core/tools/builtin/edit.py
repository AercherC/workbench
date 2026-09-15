"""
精确字符串替换编辑工具。

职责：以唯一 old_string → new_string 精确替换的方式修改既有文本文件，
与 write_file 整文件重写互补 —— 改动半径机制性约束在两个串之间，
未提及内容物理上不可能被触碰。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：读状态校验（乐观并发）→ 精确匹配与唯一性守卫 → 原样写回 → 刷新指纹。

设计拍板（对照 Claude Code / OpenCode，见 docs/next_phase_gap_analysis.md）：
- 只做严格精确匹配，不做模糊级联：模糊替换每级都在猜意图，改错位置的代价
  远大于查不中的代价；"not found / 多处命中"是确定性失败，原样交还模型自纠。
- stale-read 折中（CC v2.1.208）：不变式是"本次替换相对要提交的版本无歧义"
  而非"看过最新版本"——old_string 在当前磁盘内容上仍唯一命中则放行并附提示，
  否则拒绝并要求重读；write_file 无此歧义空间，保持严格（见 file_state.py）。
- CRLF 对齐回退：仅当精确匹配失败且文件含 \\r\\n 时，用行尾归一对再匹配一次；
  仍属精确匹配，不引入任何模糊容错（new_string 同步转 CRLF，保持文件风格）。
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from kama_claude.core.tools.base import BaseTool, ToolPreflightResult, ToolResult
from kama_claude.core.tools.file_state import NEVER_READ, STALE, FileStateRegistry
from kama_claude.core.tools.workspace import resolve_structured_write_path

_MAX_BYTES = 256 * 1024  # 256 KB，与 read_file 同口径
_MAX_EDITABLE = 512 * 1024  # 512 KB：edit 允许略大于 read 上限的既有文件


class EditParams(BaseModel):
    """校验编辑工具的路径与替换串参数。"""

    model_config = ConfigDict(extra="ignore")
    path: str
    old_string: str
    new_string: str
    replace_all: bool = False


class EditTool(BaseTool):
    """对文本文件做唯一精确匹配的字符串替换。"""

    params_model = EditParams
    name = "edit"
    description = (
        "Replace an exact string in an existing text file. "
        "old_string must match the file content exactly (including whitespace and "
        "indentation) and be unique — include enough surrounding lines to disambiguate, "
        "or pass replace_all to replace every occurrence. "
        "Read the file first: edits require a prior read of the current file."
    )
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Path of the file to edit, relative or absolute.",
            },
            "old_string": {
                "type": "string",
                "description": "Exact text to replace; must appear in the file.",
            },
            "new_string": {
                "type": "string",
                "description": "Replacement text (may be empty to delete).",
            },
            "replace_all": {
                "type": "boolean",
                "description": "Replace every occurrence instead of requiring uniqueness.",
            },
        },
        "required": ["path", "old_string", "new_string"],
    }

    # workspace 为路径解析根；file_state 为 run 级读状态注册表（None 时跳过新鲜度校验）
    def __init__(
        self,
        workspace: Path | None = None,
        file_state: FileStateRegistry | None = None,
    ) -> None:
        self._workspace = workspace
        self._file_state = file_state

    # 在权限审批前检查目标边界、文件存在性和本 run 的 read-before-edit 前置条件
    def preflight(self, params: dict[str, object]) -> ToolPreflightResult:
        p = EditParams.model_validate(params)
        path = resolve_structured_write_path(p.path, self._workspace)
        if path is None:
            return ToolPreflightResult(
                ok=False,
                content="structured writes must stay inside the session workspace",
                error_type="workspace_boundary",
            )
        if not path.exists():
            return ToolPreflightResult(
                ok=False,
                content=f"file not found: {path}",
                error_type="precondition",
            )
        if path.is_dir():
            return ToolPreflightResult(
                ok=False,
                content=f"not a file (directory): {path}",
                error_type="precondition",
            )
        if self._file_state is not None:
            state = self._file_state.state(path)
            if state == NEVER_READ:
                return ToolPreflightResult(
                    ok=False,
                    content="File has not been read yet. Read it first before editing it.",
                    error_type="precondition",
                )
            if state == STALE:
                return ToolPreflightResult(
                    ok=False,
                    content=(
                        "File has been modified since read, either by the user or by a "
                        "process. Read it again before attempting to edit it."
                    ),
                    error_type="precondition",
                )
        return ToolPreflightResult()

    # 精确匹配替换并原样写回；路径/读状态/匹配性各类失败返回结构化错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = EditParams.model_validate(params)
        path = resolve_structured_write_path(p.path, self._workspace)
        if path is None:
            return ToolResult(
                content="structured writes must stay inside the session workspace",
                is_error=True,
                error_type="workspace_boundary",
            )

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
            if size > _MAX_EDITABLE:
                return ToolResult(
                    content=f"file too large to edit: {size} bytes (limit {_MAX_EDITABLE})",
                    is_error=True,
                    error_type="runtime_error",
                )
            raw = path.read_bytes()
        except OSError as exc:
            return ToolResult(content=str(exc), is_error=True, error_type="runtime_error")
        if b"\x00" in raw[:4096]:
            return ToolResult(
                content=f"binary file, refusing to edit as text: {path}",
                is_error=True,
                error_type="runtime_error",
            )
        text = raw.decode("utf-8", errors="replace")

        # --- 读状态校验（乐观并发，CC v2.1.208 折中） -------------------------
        external_note = ""
        if self._file_state is not None:
            state = self._file_state.state(path)
            if state == NEVER_READ:
                return ToolResult(
                    content="File has not been read yet. Read it first before editing it.",
                    is_error=True,
                    error_type="precondition",
                )
            if state == STALE:
                count_now = self._match_count(text, p.old_string)
                if count_now > 0:
                    # old_string 在当前磁盘内容上仍命中 → 放行，但必须告知有外部改动
                    external_note = (
                        "Note: the file was modified since your last read "
                        "(by the user or another process); "
                        "the edit was applied on top of the current content.\n"
                    )
                else:
                    return ToolResult(
                        content=(
                            "File has been modified since read, either by the user or by a "
                            "process. Read it again before attempting to edit it."
                        ),
                        is_error=True,
                        error_type="precondition",
                    )

        if p.old_string == p.new_string:
            return ToolResult(
                content="No changes to apply: old_string and new_string are identical.",
                is_error=True,
                error_type="runtime_error",
            )

        # --- 精确匹配与唯一性守卫 ---------------------------------------------
        count = self._match_count(text, p.old_string)
        if count == 0:
            return ToolResult(
                content=(
                    "String to replace not found in file. "
                    "It must match exactly, including whitespace and indentation."
                ),
                is_error=True,
                error_type="runtime_error",
            )
        if count > 1 and not p.replace_all:
            return ToolResult(
                content=(
                    f"Found {count} matches of the string to replace. "
                    "Provide more surrounding lines to make the match unique, "
                    "or pass replace_all to replace every occurrence."
                ),
                is_error=True,
                error_type="runtime_error",
            )

        new_text = self._apply(text, p.old_string, p.new_string, p.replace_all)
        try:
            # newline="" 禁止平台换行翻译：除被替换的 span 外逐字节保真
            path.write_text(new_text, encoding="utf-8", newline="")
        except OSError as exc:
            return ToolResult(content=str(exc), is_error=True, error_type="runtime_error")
        if self._file_state is not None:
            self._file_state.record(path)

        replaced = "all occurrences" if p.replace_all else "1 occurrence"
        return ToolResult(content=f"{external_note}edited {path}: replaced {replaced}")

    # 统计 old_string 在 text 中的有效命中数（含 CRLF 对齐回退）
    @staticmethod
    def _match_count(text: str, old_string: str) -> int:
        count = text.count(old_string)
        if count == 0 and "\r\n" in text and "\r\n" not in old_string and "\n" in old_string:
            # CRLF 对齐回退：模型按 \n 书写 old_string、文件是 CRLF 时仍属"精确内容"匹配
            count = text.count(old_string.replace("\n", "\r\n"))
        return count

    # 执行替换；CRLF 回退命中时 new_string 同步转 CRLF，保持文件行尾风格
    @staticmethod
    def _apply(text: str, old_string: str, new_string: str, replace_all: bool) -> str:
        limit = -1 if replace_all else 1
        if old_string in text:
            return text.replace(old_string, new_string, limit)
        old_crlf = old_string.replace("\n", "\r\n")
        new_crlf = new_string.replace("\n", "\r\n")
        return text.replace(old_crlf, new_crlf, limit)


__all__ = ["EditTool"]
