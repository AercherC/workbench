"""
工具系统异常。

职责：定义限流异常（rate_limited），供 invoke_tool 归类为可重试错误。
架构位置：位于 Agent 能力执行层，由 AgentLoop 调用，并受工具注册、权限和外部协议约束。
主要流程：注册或调用阶段抛出异常，上层转换为结构化工具结果和运行事件。
"""

from __future__ import annotations


class RateLimitedError(Exception):
    """Raised by a tool when the upstream service is rate-limiting the request."""


# 权限和策略控制结果不属于工具执行失败，不应进入恢复失败链
CONTROL_OUTCOME_ERROR_CLASSES = frozenset(
    {
        "permission_denied",
        "permission_timeout",
        "permission_cancelled",
        "permission_interrupted",
        "policy_denied",
        "user_cancelled",
        "workspace_boundary",
    }
)


# 判断错误是否表示控制面拒绝而非执行面失败
def is_control_outcome(error_type: str | None) -> bool:
    return error_type in CONTROL_OUTCOME_ERROR_CLASSES

