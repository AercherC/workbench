"""
权限层异常。

职责：定义权限层对外抛出的领域异常，供工具调用与上层处理器统一转换。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：审批或策略阶段抛出，调用器捕获后转换为结构化工具结果和拒绝事件。
"""

from __future__ import annotations


class PermissionDeniedError(Exception):
    """Raised when a tool call is rejected by the permission layer."""
