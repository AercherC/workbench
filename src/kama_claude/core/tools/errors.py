"""
工具系统异常。

职责：定义未知工具、参数错误和执行失败等工具层领域异常。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：注册或调用阶段抛出异常，上层转换为结构化工具结果和运行事件。
"""

from __future__ import annotations


class RateLimitedError(Exception):
    """Raised by a tool when the upstream service is rate-limiting the request."""

