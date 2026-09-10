"""
OpenAI 兼容模型实现。

职责：把统一 LLMProvider 接口适配到 OpenAI 兼容端点（OpenAI / DeepSeek / 自建网关）。
架构位置：位于模型适配层，上接 AgentLoop，下接具体大模型 SDK 和流式接口。
主要流程：转换消息与工具 schema、发起流式请求、转换文本与工具事件，并汇总令牌用量。
不负责定义或组装 Agent system prompt。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import UTC, datetime
from typing import Any

import httpx
from openai import AsyncOpenAI

from kama_claude.core.bus.events import LlmModelSelectedEvent, LlmTokenEvent, LlmUsageEvent
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock, UsageStats

_MODEL_CONTEXT_WINDOWS: dict[str, int] = {
    "deepseek-chat": 65_536,
    "deepseek-reasoner": 65_536,
    "qwen-plus": 131_072,
    "qwen-max": 32_768,
    "gpt-4o": 128_000,
    "gpt-4o-mini": 128_000,
}

_DEFAULT_CONTEXT_WINDOW = 131_072
_MAX_TOKENS = 8_192
_MAX_STREAM_RETRIES = 3
_RETRY_BACKOFF_S = (1.0, 2.0, 4.0)

log = logging.getLogger(__name__)


# 返回指定模型的最大 context window token 数
def _context_window(model: str) -> int:
    return _MODEL_CONTEXT_WINDOWS.get(model, _DEFAULT_CONTEXT_WINDOW)


# 返回当前 UTC 时间的 ISO 8601 字符串
def _now() -> str:
    return datetime.now(UTC).isoformat()


# 把 Anthropic 风格的 input_schema 工具定义转换为 OpenAI function 工具定义
def _tools_to_openai(tool_schemas: list[dict[str, object]]) -> list[dict[str, object]]:
    return [
        {
            "type": "function",
            "function": {
                "name": schema.get("name", ""),
                "description": schema.get("description", ""),
                "parameters": schema.get("input_schema")
                or {"type": "object", "properties": {}},
            },
        }
        for schema in tool_schemas
    ]


# 把 Anthropic 风格 content blocks 转换为 OpenAI chat 消息数组
def _messages_to_openai(messages: list[dict[str, object]]) -> list[dict[str, object]]:
    converted: list[dict[str, object]] = []
    for message in messages:
        role = str(message.get("role", "user"))
        content = message.get("content")

        # 纯字符串内容（用户目标、system 等）原样透传
        if isinstance(content, str):
            converted.append({"role": role, "content": content})
            continue
        if not isinstance(content, list):
            converted.append({"role": role, "content": ""})
            continue

        # assistant：文本合并为 content，tool_use 转为 tool_calls
        if role == "assistant":
            text_parts: list[str] = []
            tool_calls: list[dict[str, object]] = []
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "text":
                    text_parts.append(str(block.get("text", "")))
                elif btype == "tool_use":
                    tool_calls.append(
                        {
                            "id": str(block.get("id", "")),
                            "type": "function",
                            "function": {
                                "name": str(block.get("name", "")),
                                "arguments": json.dumps(
                                    block.get("input") or {}, ensure_ascii=False
                                ),
                            },
                        }
                    )
            entry: dict[str, object] = {
                "role": "assistant",
                "content": "".join(text_parts) or None,
            }
            if tool_calls:
                entry["tool_calls"] = tool_calls
            converted.append(entry)
            continue

        # user：tool_result 拆成独立 tool 消息，文本块合并为一条 user 消息
        text_parts = []
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "tool_result":
                converted.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(block.get("tool_use_id", "")),
                        "content": str(block.get("content", "")),
                    }
                )
            elif btype == "text":
                text_parts.append(str(block.get("text", "")))
        if text_parts:
            converted.append({"role": "user", "content": "".join(text_parts)})

    return converted


# 把 OpenAI finish_reason 映射为内部 stop_reason
def _map_finish_reason(reason: str | None) -> str:
    if reason == "tool_calls":
        return "tool_use"
    if reason == "length":
        return "max_tokens"
    return "end_turn"


class OpenAIProvider:
    # 初始化 OpenAI 兼容客户端；client 可在测试时注入以跳过 API key 检查
    """使用 OpenAI SDK 实现统一的大模型流式调用协议，适配 OpenAI 兼容端点。"""

    def __init__(self, model: str, client: Any = None) -> None:
        if client is None:
            api_key = os.environ.get("OPENAI_API_KEY")
            if not api_key:
                raise SystemExit("OPENAI_API_KEY not set")
            self._client: Any = AsyncOpenAI(api_key=api_key)
        else:
            self._client = client
        self._model = model

    # 流式调用 OpenAI 兼容 API，逐 token 发布事件并返回 LlmResponse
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
        await bus.publish(
            LlmModelSelectedEvent(run_id=run_id, model=self._model, strategy="static", ts=_now())
        )

        oai_messages = _messages_to_openai(messages)
        if system:
            oai_messages = [{"role": "system", "content": system}, *oai_messages]

        kwargs: dict[str, object] = {
            "model": self._model,
            "max_tokens": _MAX_TOKENS,
            "messages": oai_messages,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        tools = _tools_to_openai(tool_schemas)
        if tools:
            kwargs["tools"] = tools

        text_parts: list[str] = []
        # index → {id, name, arguments}：流式 tool_call 增量按 index 累积
        tool_acc: dict[int, dict[str, str]] = {}
        stop_reason = "end_turn"
        usage: Any = None

        for attempt in range(1, _MAX_STREAM_RETRIES + 1):
            text_parts = []
            tool_acc = {}
            stop_reason = "end_turn"
            try:
                stream = await self._client.chat.completions.create(**kwargs)
                async for chunk in stream:
                    chunk_usage = getattr(chunk, "usage", None)
                    if chunk_usage is not None:
                        usage = chunk_usage
                    choices = getattr(chunk, "choices", None)
                    if not choices:
                        continue
                    choice = choices[0]
                    if choice.finish_reason:
                        stop_reason = _map_finish_reason(choice.finish_reason)
                    delta = choice.delta
                    if delta is None:
                        continue
                    if delta.content:
                        # Only publish token events on the first attempt to avoid TUI duplicates
                        if attempt == 1:
                            await bus.publish(
                                LlmTokenEvent(run_id=run_id, token=delta.content, ts=_now())
                            )
                        text_parts.append(delta.content)
                    for call in delta.tool_calls or []:
                        slot = tool_acc.setdefault(
                            call.index, {"id": "", "name": "", "arguments": ""}
                        )
                        if call.id:
                            slot["id"] = call.id
                        function = getattr(call, "function", None)
                        if function is not None:
                            if function.name:
                                slot["name"] = function.name
                            if function.arguments:
                                slot["arguments"] += function.arguments
                break  # success
            except (httpx.RemoteProtocolError, httpx.ReadError, httpx.ConnectError) as exc:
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

        input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        context_pct = input_tokens / _context_window(self._model)

        await bus.publish(
            LlmUsageEvent(
                run_id=run_id,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cache_read_input_tokens=0,
                cache_creation_input_tokens=0,
                context_pct=context_pct,
                ts=_now(),
            )
        )

        tool_calls: list[ToolCallBlock] = []
        for index in sorted(tool_acc):
            slot = tool_acc[index]
            if not slot["name"]:
                continue
            try:
                parsed = json.loads(slot["arguments"]) if slot["arguments"] else {}
            except json.JSONDecodeError:
                parsed = {}
            tool_calls.append(
                ToolCallBlock(
                    id=slot["id"] or f"call_{index}",
                    name=slot["name"],
                    input=parsed if isinstance(parsed, dict) else {},
                )
            )

        return LlmResponse(
            stop_reason=stop_reason,
            tool_calls=tool_calls,
            text="".join(text_parts),
            thinking_blocks=[],
            usage=UsageStats(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                context_pct=context_pct,
            ),
        )
