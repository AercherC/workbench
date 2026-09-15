"""
权限控制包。

职责：集中导出权限策略、决策枚举与审批协调器，是工具执行前的统一控制面。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：调用方用策略计算决策，需要交互时交给 PermissionManager 挂起等待用户响应。
"""

from kama_claude.core.permissions.errors import PermissionDeniedError
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.permissions.policy import (
    DEFAULT_POLICIES,
    PermissionDecision,
    PermissionMode,
    ToolPolicy,
)

__all__ = [
    "DEFAULT_POLICIES",
    "PermissionDecision",
    "PermissionMode",
    "PermissionDeniedError",
    "PermissionManager",
    "ToolPolicy",
]
