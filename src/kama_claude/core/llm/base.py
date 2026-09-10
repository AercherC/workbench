"""
大模型抽象接口。

职责：规定 AgentLoop 可依赖的 Provider 能力，避免核心循环绑定具体 SDK。
架构位置：位于模型适配层，上接 AgentLoop，下接具体大模型 SDK 和流式接口。
主要流程：调用方提交消息、工具与系统提示词，实现类返回统一的异步流式事件。
"""

from __future__ import annotations

from typing import Protocol

from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse


class LLMProvider(Protocol):
    # 流式调用 LLM 并发布进度事件，返回完整响应
    """定义 AgentLoop 所依赖的大模型异步流式调用协议。"""

    async def chat(
        self,
        messages: list[dict[str, object]],
        tool_schemas: list[dict[str, object]],
        bus: EventBus,
        run_id: str,
        *,
        step: int = 0,
        system: str | None = None,
    ) -> LlmResponse:
        """提交消息和工具定义，以统一响应结构返回一次完整的模型流式结果。"""
        ...

