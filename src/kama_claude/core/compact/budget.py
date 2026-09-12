"""
上下文令牌预算。

职责：估算消息规模并裁剪过大的工具结果，为压缩决策提供基础数据。
架构位置：位于上下文管理层，为 AgentRunner 和 AgentLoop 提供长期信息及窗口控制。
主要流程：计算系统提示词、消息和输出预留量，超过阈值时缩减工具内容或触发摘要。
"""

from __future__ import annotations

from typing import Any

TOOL_RESULT_LIMIT = 8_000
TOOL_RESULT_KEEP = 4_000


# 对单个工具输出文本做内存截断（保留前缀 + 省略标记），与 truncate_tool_results 同口径
def truncate_tool_output(
    text: str,
    limit: int = TOOL_RESULT_LIMIT,
    keep: int = TOOL_RESULT_KEEP,
) -> str:
    """loop 在 tool_result 进入 messages 前调用，防止单个超长输出撑爆上下文。

    口径与 truncate_tool_results 完全一致：超过 limit 时保留前 keep 个字符并追加
    省略标记（指向 run events 可找回全文），不做头尾双向保留（既有测试锁定该行为）。
    """
    if len(text) <= limit:
        return text
    omitted = len(text) - keep
    return text[:keep] + f"\n[... {omitted} chars omitted. Full output in run events.]"


# 对消息列表中超长的 tool_result 内容做内存截断，返回处理后的新列表
def truncate_tool_results(
    messages: list[dict[str, Any]],
    limit: int = TOOL_RESULT_LIMIT,
    keep: int = TOOL_RESULT_KEEP,
) -> list[dict[str, Any]]:
    result = []
    for msg in messages:
        if msg.get("role") != "user":
            result.append(msg)
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            result.append(msg)
            continue
        new_blocks = []
        for block in content:
            if block.get("type") == "tool_result" and isinstance(block.get("content"), str):
                block = dict(block)
                block["content"] = truncate_tool_output(block["content"], limit, keep)
            new_blocks.append(block)
        result.append({**msg, "content": new_blocks})
    return result

