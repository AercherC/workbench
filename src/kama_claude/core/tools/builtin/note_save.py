"""
会话笔记工具。

职责：允许 Agent 将需跨上下文压缩保留的信息写入当前会话 notes.md。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：接收笔记文本，通过 SessionStore 关联 session 与 run 追加保存并返回确认。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from kama_claude.core.session.store import SessionStore
from kama_claude.core.tools.base import BaseTool, ToolResult


class NoteSaveParams(BaseModel):
    """校验写入会话长期笔记的文本参数。"""

    model_config = ConfigDict(extra="ignore")
    content: str


class NoteSaveTool(BaseTool):
    """把重要信息追加到当前会话的 notes.md。"""

    params_model = NoteSaveParams
    name = "note_save"
    description = (
        "Save a concise fact or decision to this session's notes. "
        "These notes are visible in future turns of the same session."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "content": {
                "type": "string",
                "description": "The durable fact or decision to remember.",
            },
        },
        "required": ["content"],
    }

    # 绑定当前 session 与 run，使工具调用能写入对应 notes.md
    def __init__(self, store: SessionStore, session_id: str, run_id: str) -> None:
        self._store = store
        self._session_id = session_id
        self._run_id = run_id

    # 将非空 content 追加到 session notes.md
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        content = NoteSaveParams.model_validate(params).content.strip()
        if not content:
            return ToolResult(
                content="empty content",
                is_error=True,
                error_type="runtime_error",
            )
        self._store.append_note(self._session_id, content, self._run_id)
        return ToolResult(content="saved")

