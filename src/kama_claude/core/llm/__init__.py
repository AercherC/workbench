"""
大模型接入包。

职责：定义统一模型接口、Anthropic 与 OpenAI 兼容实现和流式响应类型，隔离 SDK 与 Agent 循环。
架构位置：位于模型适配层，上接 AgentLoop，下接具体大模型 SDK 和流式接口。
主要流程：AgentLoop 提交消息和工具定义，Provider 调用模型并返回标准化流式事件。
"""

import os

from kama_claude.core.llm.base import LLMProvider
from kama_claude.core.llm.openai_provider import OpenAIProvider
from kama_claude.core.llm.provider import AnthropicProvider
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock, UsageStats

__all__ = [
    "AnthropicProvider",
    "OpenAIProvider",
    "LLMProvider",
    "LlmResponse",
    "ToolCallBlock",
    "UsageStats",
    "make_provider",
]


# 根据 KAMA_LLM_PROVIDER 环境变量选择 LLM 提供商实现，默认 Anthropic
def make_provider(model: str) -> LLMProvider:
    # 仅测试环境启用确定性 Provider，支持真实 daemon 恢复 E2E 而不依赖外部 API。
    if os.environ.get("KAMA_TEST_LLM") == "recovery":
        from kama_claude.core.llm.test_provider import RecoveryTestProvider

        return RecoveryTestProvider()
    if os.environ.get("KAMA_LLM_PROVIDER", "anthropic").lower() == "openai":
        return OpenAIProvider(model)
    return AnthropicProvider(model)
