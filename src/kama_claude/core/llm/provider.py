"""
Anthropic 模型实现。

职责：把统一 LLMProvider 接口适配到 Anthropic SDK，处理流式内容和缓存。
架构位置：位于模型适配层，上接 AgentLoop，下接具体大模型 SDK 和流式接口。
主要流程：转换请求参数、发起流式请求、转换文本与工具事件，并汇总令牌用量。
不负责定义或组装 Agent system prompt。
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime
from typing import Any

import anthropic
import httpx
import httpx2

from kama_claude.core.bus.events import LlmTokenEvent, LlmUsageEvent
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock, UsageStats

_MODEL_CONTEXT_WINDOWS: dict[str, int] = {
    "claude-sonnet-4-6": 200_000,
    "claude-haiku-4-5-20251001": 200_000,
    "claude-opus-4-7": 200_000,
    # DeepSeek：context length 1M（见 https://api-docs.deepseek.com/quick_start/pricing）。
    # deepseek-v4-flash / deepseek-chat / deepseek-reasoner 均被服务端路由到 deepseek-flash
    # （即 DeepSeek-V4.1-Flash），故统一按 1M 计算上下文占用率，避免回退到 200K 默认值而高估 5 倍。
    "deepseek-flash": 1_000_000,
    "deepseek-v4-flash": 1_000_000,
    "deepseek-chat": 1_000_000,
    "deepseek-reasoner": 1_000_000,
    "deepseek-v4-pro": 1_000_000,
    "deepseek-v4-flash-vision-exp": 1_000_000,
}

_MAX_STREAM_RETRIES = 3
_RETRY_BACKOFF_S = (1.0, 2.0, 4.0)
# anthropic SDK 1.4 的传输栈是 httpx2（异常类与 httpx 不同源），openai SDK 用 httpx；
# 且 anthropic 在连接阶段把传输错误包成 anthropic.APIConnectionError，流中断才抛
# httpx2 裸异常——两类都要接，否则流重试在 Anthropic 路径上是死代码
# （P3 批测实测：E02 3/3 llm_error=流中断裸异常；REC01-04 4/4=连接包装异常）
_STREAM_RETRY_ERRORS: tuple[type[BaseException], ...] = (
    httpx.RemoteProtocolError,
    httpx.ReadError,
    httpx.ConnectError,
    httpx2.RemoteProtocolError,
    httpx2.ReadError,
    httpx2.ConnectError,
    anthropic.APIConnectionError,
)

log = logging.getLogger(__name__)


# 返回指定模型的最大 context window token 数
def _context_window(model: str) -> int:
    return _MODEL_CONTEXT_WINDOWS.get(model, 200_000)


# 返回当前 UTC 时间的 ISO 8601 字符串
def _now() -> str:
    return datetime.now(UTC).isoformat()


# 为增量缓存标记最后一条消息（对话前缀滚动缓存断点，Anthropic 官方 agent 模式）
def _with_incremental_cache(
    messages: list[dict[str, object]],
) -> list[dict[str, object]]:
    """把 cache_control 挂到最后一条消息的最后一个内容块上，使对话前缀随轮次增量命中缓存。

    不修改调用方的 messages（loop 的存活列表）；单条消息（首步调用 / 一次性压缩请求）
    没有可增量缓存的前缀，原样返回以避免无意义的缓存写入开销（写为 1.25x，读为 0.1x）。
    断点预算：system + 最后一个 tool schema + 最后一条消息 = 3 个，低于 4 个上限。
    """
    if len(messages) < 2:
        return list(messages)
    last = messages[-1]
    content = last.get("content")
    if isinstance(content, str):
        new_content: list[dict[str, object]] = [
            {"type": "text", "text": content, "cache_control": {"type": "ephemeral"}}
        ]
        new_last = {**last, "content": new_content}
    elif isinstance(content, list) and content:
        blocks = list(content)
        tail = dict(blocks[-1]) if isinstance(blocks[-1], dict) else {}
        tail.setdefault("cache_control", {"type": "ephemeral"})
        blocks[-1] = tail
        new_last = {**last, "content": blocks}
    else:
        new_last = dict(last)
    return [*messages[:-1], new_last]


class AnthropicProvider:
    # 初始化 Anthropic 客户端；client 可在测试时注入以跳过 API key 检查
    """使用 Anthropic SDK 实现统一的大模型流式调用协议。"""

    def __init__(self, model: str, client: Any = None) -> None:
        if client is None:
            api_key = os.environ.get("ANTHROPIC_API_KEY")
            if not api_key:
                raise SystemExit("ANTHROPIC_API_KEY not set")
            self._client: Any = anthropic.AsyncAnthropic(api_key=api_key)
        else:
            self._client = client
        self._model = model

    # 流式调用 Anthropic API，逐 token 发布事件并返回 LlmResponse；网络中断时自动重试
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
        system_blocks: list[dict[str, object]] = [
            {
                "type": "text",
                "text": system or "",
                "cache_control": {"type": "ephemeral"},
            },
        ]

        tools: list[dict[str, object]] = list(tool_schemas)
        if tools:
            last = dict(tools[-1])
            last["cache_control"] = {"type": "ephemeral"}
            tools = tools[:-1] + [last]

        kwargs: dict[str, object] = {
            "model": self._model,
            "max_tokens": 8192,
            "system": system_blocks,
            "messages": _with_incremental_cache(messages),
        }
        if tools:
            kwargs["tools"] = tools

        text_parts: list[str] = []
        final_message: Any = None

        for attempt in range(1, _MAX_STREAM_RETRIES + 1):
            text_parts = []
            try:
                async with self._client.messages.stream(**kwargs) as stream:
                    async for text in stream.text_stream:
                        # Only publish token events on the first attempt to avoid TUI duplicates
                        if attempt == 1:
                            await bus.publish(LlmTokenEvent(run_id=run_id, token=text, ts=_now()))
                        text_parts.append(text)
                    final_message = await stream.get_final_message()
                break  # success
            except _STREAM_RETRY_ERRORS as exc:
                if attempt == _MAX_STREAM_RETRIES:
                    log.error(
                        "stream failed after %d attempts run_id=%s step=%d: %s",
                        _MAX_STREAM_RETRIES, run_id, step, exc,
                    )
                    raise
                delay = _RETRY_BACKOFF_S[attempt - 1]
                log.warning(
                    "stream dropped (attempt %d/%d) run_id=%s step=%d: %s — retrying in %.0fs",
                    attempt, _MAX_STREAM_RETRIES, run_id, step, exc, delay,
                )
                await asyncio.sleep(delay)

        assert final_message is not None

        usage = final_message.usage
        cache_read: int = getattr(usage, "cache_read_input_tokens", 0) or 0
        cache_create: int = getattr(usage, "cache_creation_input_tokens", 0) or 0
        # Anthropic 协议的 input_tokens 不含缓存命中部分（cache_read/create 单列）；
        # 上下文占用率必须按全量计，否则缓存越生效压缩触发器越失灵（2026-09-12 实测发现）
        context_pct = (
            usage.input_tokens + cache_read + cache_create
        ) / _context_window(self._model)

        await bus.publish(
            LlmUsageEvent(
                run_id=run_id,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_read_input_tokens=cache_read,
                cache_creation_input_tokens=cache_create,
                context_pct=context_pct,
                ts=_now(),
            )
        )

        tool_calls: list[ToolCallBlock] = []
        thinking_blocks: list[dict[str, object]] = []
        for block in final_message.content:
            if block.type == "tool_use":
                tool_calls.append(
                    ToolCallBlock(id=block.id, name=block.name, input=dict(block.input))
                )
            elif block.type == "thinking":
                # thinking blocks must be passed back verbatim in subsequent requests
                thinking_blocks.append(
                    {"type": "thinking", "thinking": block.thinking, "signature": block.signature}
                )

        return LlmResponse(
            stop_reason=final_message.stop_reason or "end_turn",
            tool_calls=tool_calls,
            text="".join(text_parts),
            thinking_blocks=thinking_blocks,
            usage=UsageStats(
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_read_input_tokens=cache_read,
                cache_creation_input_tokens=cache_create,
                context_pct=context_pct,
            ),
        )

