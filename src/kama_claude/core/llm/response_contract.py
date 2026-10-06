"""
模型响应契约校验与 assistant 消息转换。

职责：集中维护 AgentLoop 接收的内部模型响应边界，并将已校验响应转换为
上下文可提交的 assistant content blocks。
架构位置：位于模型适配层与 AgentLoop 之间，不依赖运行状态、工具执行或持久化。
"""

from __future__ import annotations

from kama_claude.core.llm.types import LlmResponse, ToolCallBlock


# 校验 Provider 响应契约，拒绝无法安全提交到 assistant history 的响应
def validate_llm_response(response: object) -> None:
    if not isinstance(response, LlmResponse):
        raise ValueError("provider returned a non-LlmResponse value")
    if response.stop_reason not in {"end_turn", "tool_use", "max_tokens"}:
        raise ValueError(f"unsupported stop_reason: {response.stop_reason!r}")
    if not isinstance(response.text, str):
        raise ValueError("provider response text must be a string")
    if not isinstance(response.tool_calls, list):
        raise ValueError("provider response tool_calls must be a list")

    seen_ids: set[str] = set()
    for tool_call in response.tool_calls:
        if not isinstance(tool_call, ToolCallBlock):
            raise ValueError("provider response contains an invalid tool call")
        if (
            not isinstance(tool_call.id, str)
            or not isinstance(tool_call.name, str)
            or not tool_call.id.strip()
            or not tool_call.name.strip()
        ):
            raise ValueError("provider tool call id and name must be non-empty")
        if tool_call.id in seen_ids:
            raise ValueError("provider response contains duplicate tool call ids")
        if not isinstance(tool_call.input, dict):
            raise ValueError("provider tool call input must be an object")
        seen_ids.add(tool_call.id)

    if response.stop_reason == "tool_use" and not response.tool_calls:
        raise ValueError("tool_use response must contain at least one tool call")
    if response.stop_reason == "end_turn" and response.tool_calls:
        raise ValueError("end_turn response must not contain tool calls")


# 将已校验的模型响应按原顺序转换为 assistant content blocks
def response_content_blocks(response: LlmResponse) -> list[dict[str, object]]:
    # 只浅复制列表，保留 thinking 字典及其未知字段的原对象身份
    blocks: list[dict[str, object]] = list(response.thinking_blocks)
    if response.text:
        blocks.append({"type": "text", "text": response.text})
    # 直接复用工具输入对象，保持模型给出的调用顺序和参数内容
    for tool_call in response.tool_calls:
        blocks.append(
            {
                "type": "tool_use",
                "id": tool_call.id,
                "name": tool_call.name,
                "input": tool_call.input,
            }
        )
    return blocks
