"""
模型流式类型。

职责：定义文本增量、工具调用、用量和完成原因等内部标准数据结构。
架构位置：位于模型适配层，上接 AgentLoop，下接具体大模型 SDK 和流式接口。
主要流程：Provider 产生这些类型，AgentLoop 消费并转成上下文更新与运行事件。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class UsageStats:
    """记录一次模型调用的输入、输出和缓存令牌用量。"""

    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    context_pct: float = 0.0


@dataclass
class ToolCallBlock:
    """表示模型请求执行工具时的名称、标识和参数。"""

    id: str
    name: str
    input: dict[str, object]


@dataclass
class LlmResponse:
    """汇总一次模型响应的文本、工具调用、用量和停止原因。"""

    stop_reason: str  # "end_turn" | "tool_use"
    tool_calls: list[ToolCallBlock] = field(default_factory=list)
    text: str = ""
    usage: UsageStats | None = None
    # thinking blocks from extended thinking — must be preserved verbatim in conversation history
    thinking_blocks: list[dict[str, object]] = field(default_factory=list)

