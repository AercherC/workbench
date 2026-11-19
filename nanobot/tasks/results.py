"""任务工具的结构化结果；权限与指标不依赖正文关键词。"""
from __future__ import annotations

from typing import Literal

from nanobot.agent.tools.base import ToolResult


class TaskToolResult(ToolResult):
    """保留执行边界的结构化分类，供指标消费；正文不决定权限事实。"""

    status: str
    reason: str
    exit_code: int | None

    def __getnewargs_ex__(self):
        """Runner 的 checkpoint 深复制保留结构化分类。"""
        return ((str(self),), {"status": self.status, "reason": self.reason, "exit_code": self.exit_code})

    def __new__(cls, content: str, *, status: Literal['success', 'failure', 'denied'],
                reason: str = '', exit_code: int | None = None) -> TaskToolResult:
        """只有确实取得的进程退出码才能作为独立验证证据。"""
        result = str.__new__(cls, content)
        result.is_error = status != 'success'
        result.status, result.reason, result.exit_code = status, reason, exit_code
        return result

