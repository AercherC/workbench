"""
LLM 载荷 trace（T3 评测基建，eval 层自有）。

职责：包装 LLMProvider 把每次 chat 的完整请求/响应落到 JSONL，作为 system-reminder
注入（写后/A2/doom）唯一的载荷证据。
架构位置：位于 Eval 证据收集层——2026-09-13 起 agent 产品路径不再携带 trace 子系统，
本模块随 KamaEval 迁入 eval 层（复用 core 的 EventBus / LLM 类型，不修改 Agent 核心）。
主要流程：TracingProvider 在 chat() 前后 emit 记录，TraceWriter 经异步队列非阻塞落盘。
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.base import LLMProvider
from kama_claude.core.llm.types import LlmResponse

# 追踪记录所属的三层之一：IPC 协议、进程内事件、LLM 调用（eval 证据只用到 llm 层）
TraceLayer = Literal["ipc", "event", "llm"]


class TraceRecord(BaseModel):
    """封装一条统一格式的系统追踪记录。"""

    model_config = ConfigDict(extra="ignore")

    ts: str
    direction: str
    layer: TraceLayer
    kind: str
    run_id: str | None = None
    step: int | None = None
    client_id: str | None = None
    data: dict[str, Any]


# 返回当前 UTC 时间，统一 payload trace 的时间戳格式
def _now() -> str:
    return datetime.now(UTC).isoformat()


class TraceWriter:
    """trace 记录写入器：通过异步队列把 TraceRecord 非阻塞地落到文件，避免阻塞调用方。"""

    # 初始化 TraceWriter；写入目标文件路径在 start() 前不会创建
    def __init__(self, path: Path) -> None:
        self._path = path
        self._queue: asyncio.Queue[TraceRecord] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None

    # 创建目录、启动后台 drain task
    async def start(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._task = asyncio.create_task(self._drain())

    # 等待队列清空后取消 drain task
    async def stop(self) -> None:
        await self._queue.join()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    # 非阻塞地将 record 放入写入队列
    def emit(self, record: TraceRecord) -> None:
        self._queue.put_nowait(record)

    # 持续从队列读取 record 并追加写入文件
    async def _drain(self) -> None:
        # encoding 必须显式 UTF-8：Windows 默认 cp936 会让含非 GBK 字符的记录直接抛
        # UnicodeEncodeError，drain task 死亡后 stop() 的 queue.join() 永久阻塞
        with open(self._path, "a", encoding="utf-8") as f:
            while True:
                record = await self._queue.get()
                try:
                    f.write(record.model_dump_json() + "\n")
                    f.flush()
                except (OSError, ValueError):
                    logging.getLogger(__name__).exception(
                        "trace writer: failed to persist record"
                    )
                finally:
                    self._queue.task_done()


class TracingProvider:
    """LLM 调用的 trace 装饰器：在每次 chat() 前后向 TraceWriter 写入完整的 API 请求/响应记录。"""

    # 包裹真实 LLMProvider，在每次 chat() 调用前后向 TraceWriter 写入完整 API I/O 记录
    def __init__(
        self,
        inner: LLMProvider,
        trace: TraceWriter,
        *,
        include_payload: bool = True,
    ) -> None:
        self._inner = inner
        self._trace = trace
        self._include_payload = include_payload

    # 记录 CORE→LLM 请求，调用真实 provider，记录 LLM→CORE 响应（含延迟）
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
        call_data: dict[str, Any]
        if self._include_payload:
            call_data = {"messages": messages, "tool_schemas": tool_schemas, "system": system}
        else:
            call_data = {
                "message_count": len(messages),
                "tool_count": len(tool_schemas),
            }

        self._trace.emit(
            TraceRecord(
                ts=_now(),
                direction="CORE→LLM",
                layer="llm",
                kind="api_call",
                run_id=run_id,
                step=step,
                data=call_data,
            )
        )

        t0 = time.monotonic()
        result = await self._inner.chat(
            messages, tool_schemas, bus, run_id, step=step, system=system
        )
        latency_ms = int((time.monotonic() - t0) * 1000)

        resp_data: dict[str, Any]
        if self._include_payload:
            resp_data = {
                "stop_reason": result.stop_reason,
                "text": result.text,
                "tool_calls": [dataclasses.asdict(tc) for tc in result.tool_calls],
                "usage": dataclasses.asdict(result.usage) if result.usage else {},
                "latency_ms": latency_ms,
            }
        else:
            resp_data = {
                "stop_reason": result.stop_reason,
                "usage": dataclasses.asdict(result.usage) if result.usage else {},
                "latency_ms": latency_ms,
            }

        self._trace.emit(
            TraceRecord(
                ts=_now(),
                direction="LLM→CORE",
                layer="llm",
                kind="api_response",
                run_id=run_id,
                step=step,
                data=resp_data,
            )
        )

        return result
