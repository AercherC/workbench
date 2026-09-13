"""
IPC 事件广播器。

职责：把进程内 EventBus 事件转换为客户端可接收的推送信封。
架构位置：位于通信契约与传输层，连接独立客户端进程和 Core 内部命令、事件处理器。
主要流程：维护订阅连接和主题过滤，收到事件后序列化并写入各客户端，清理失效连接。
"""

from __future__ import annotations

import asyncio
import fnmatch
import logging
import uuid
from dataclasses import dataclass

from pydantic import BaseModel

from kama_claude.core.bus.envelope import EventPushEnvelope

logger = logging.getLogger(__name__)


# 一条客户端订阅记录：决定要把哪些事件推往哪个连接
@dataclass
class _Subscription:
    """保存一个 IPC 事件订阅连接及其主题过滤条件。"""

    sub_id: str                       # 订阅唯一标识
    writer: asyncio.StreamWriter      # 目标客户端写流
    topics: list[str]                 # 订阅的 topic 匹配模式（支持 fnmatch glob）
    scope: str                        # "global" 或 "run:<id>"，配合 run_id 做范围过滤


class IpcEventBroadcaster:
    """事件广播器：作为 EventBus 的订阅者，把事件按 topic/scope 过滤后推送给
    匹配的已订阅客户端连接；死连接会在发送失败时被清理。"""

    def __init__(self) -> None:
        self._subscriptions: list[_Subscription] = []

    # 注册一个客户端订阅，返回 subscription_id
    def subscribe(
        self,
        writer: asyncio.StreamWriter,
        topics: list[str],
        scope: str = "global",
    ) -> str:
        sub_id = f"sub-{uuid.uuid4().hex[:8]}"
        sub = _Subscription(sub_id=sub_id, writer=writer, topics=topics, scope=scope)
        self._subscriptions.append(sub)
        return sub_id

    # 移除指定 writer 的所有订阅
    def unsubscribe(self, writer: asyncio.StreamWriter) -> None:
        self._subscriptions = [s for s in self._subscriptions if s.writer is not writer]

    # 将事件推送到所有匹配的订阅客户端，写入失败时延迟清理死连接
    async def handle(self, event: BaseModel) -> None:
        event_dict = event.model_dump()
        event_type: str = event_dict.get("type", "")
        run_id: str | None = event_dict.get("run_id")

        dead: list[asyncio.StreamWriter] = []

        for sub in list(self._subscriptions):
            if not self._matches_topic(event_type, sub.topics):
                continue
            if not self._matches_scope(run_id, sub.scope):
                continue
            try:
                envelope = EventPushEnvelope(event=event_dict)
                sub.writer.write(envelope.model_dump_json().encode() + b"\n")
                await sub.writer.drain()
            except (ConnectionResetError, BrokenPipeError, OSError):
                logger.debug("dead connection for sub %s, scheduling cleanup", sub.sub_id)
                dead.append(sub.writer)

        for writer in dead:
            self.unsubscribe(writer)

    # 检查事件类型是否匹配订阅的 topic 列表（支持 fnmatch glob 模式）
    @staticmethod
    def _matches_topic(event_type: str, topics: list[str]) -> bool:
        return any(fnmatch.fnmatch(event_type, pattern) for pattern in topics)

    # 检查事件 run_id 是否匹配订阅的 scope（global 全通，run:<id> 精确匹配）
    @staticmethod
    def _matches_scope(run_id: str | None, scope: str) -> bool:
        if scope == "global":
            return True
        if scope.startswith("run:"):
            return run_id == scope[4:]
        return False

