"""
进程内事件总线。

职责：以发布订阅方式解耦 Agent 执行组件与日志、TUI 广播等观察者。
架构位置：位于可观测性基础设施层，接收核心运行事实并提供持久化、广播或复盘能力。
主要流程：生产者发布事件，总线按订阅顺序调用处理器，并隔离单个处理器错误。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from pydantic import BaseModel

# 事件处理函数签名：接收一个已发布的事件模型，异步执行其副作用
type EventHandler = Callable[[BaseModel], Awaitable[None]]


class EventBus:
    """进程内事件总线：订阅者按注册顺序依次收到 Bus.publish 发布的事件，
    是 daemon 内部各组件（如广播器、活动翻译器）解耦通信的枢纽。"""

    def __init__(self) -> None:
        self._subscribers: list[EventHandler] = []

    # 注册一个事件处理函数
    def subscribe(self, handler: EventHandler) -> None:
        self._subscribers.append(handler)

    # 移除一个已注册的事件处理函数；未注册时静默忽略
    def unsubscribe(self, handler: EventHandler) -> None:
        try:
            self._subscribers.remove(handler)
        except ValueError:
            pass

    # 按注册顺序依次调用所有订阅者；单个处理器异常被记录并隔离，不阻断其余处理器
    async def publish(self, event: BaseModel) -> None:
        for handler in self._subscribers:
            try:
                await handler(event)
            except asyncio.CancelledError:
                raise  # 取消必须向上传播，不能被隔离逻辑吞掉
            except Exception:
                logging.getLogger(__name__).exception(
                    "event handler failed event=%s handler=%s",
                    getattr(event, "type", type(event).__name__),
                    getattr(handler, "__qualname__", repr(handler)),
                )
