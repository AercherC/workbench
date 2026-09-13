"""
事件总线单元测试。

职责：验证 EventBus 的订阅顺序投递与处理器错误隔离契约。
架构位置：位于测试层，不参与生产运行。
主要流程：构造 EventBus 与桩处理器，断言投递顺序、异常隔离与取消传播。
"""

from __future__ import annotations

import asyncio

import pytest

from kama_claude.core.bus.events import RunStartedEvent
from kama_claude.core.events.bus import EventBus


def _event() -> RunStartedEvent:
    return RunStartedEvent(run_id="r1", goal="g", ts="t")


# 功能：publish 按订阅顺序依次投递事件
# 设计：用列表记录调用顺序，断言与订阅顺序一致——顺序性是 TUI/日志/trace 消费的隐含契约
async def test_publish_delivers_in_subscription_order() -> None:
    bus = EventBus()
    order: list[str] = []

    async def _a(e: object) -> None:
        order.append("a")

    async def _b(e: object) -> None:
        order.append("b")

    bus.subscribe(_a)
    bus.subscribe(_b)
    await bus.publish(_event())
    assert order == ["a", "b"]


# 功能：单个处理器抛异常不影响其余处理器，也不向发布方传播
# 设计：docstring 契约"隔离单个处理器错误"；好处理器在坏处理器之后订阅，
# 若无隔离则 good 不会被调用且 publish 会抛——两个断言分别钉住这两条回归
async def test_publish_isolates_handler_exception() -> None:
    bus = EventBus()
    called: list[str] = []

    async def _bad(e: object) -> None:
        raise RuntimeError("handler boom")

    async def _good(e: object) -> None:
        called.append("good")

    bus.subscribe(_bad)
    bus.subscribe(_good)
    await bus.publish(_event())  # 不抛
    assert called == ["good"]


# 功能：处理器内的 CancelledError 不被隔离逻辑吞掉，原样向上传播
# 设计：run 取消路径依赖 CancelledError 穿透到 loop；用 cancel 作用域验证
# 隔离逻辑只捕获 Exception 而非 BaseException
async def test_publish_propagates_cancellation() -> None:
    bus = EventBus()

    async def _hanging(e: object) -> None:
        await asyncio.sleep(10)

    bus.subscribe(_hanging)
    with pytest.raises(asyncio.CancelledError):
        task = asyncio.ensure_future(bus.publish(_event()))
        await asyncio.sleep(0)
        task.cancel()
        await task


# 功能：unsubscribe 只移除目标处理器且重复移除保持幂等
# 设计：先注册两个处理器再移除其中一个，发布事件后只断言保留者收到，覆盖共享总线的 run 清理路径
async def test_unsubscribe_is_idempotent() -> None:
    bus = EventBus()
    called: list[str] = []

    # 记录应被移除的处理器是否错误收到事件
    async def _first(event: object) -> None:
        called.append("first")

    # 记录应保留的处理器是否正常收到事件
    async def _second(event: object) -> None:
        called.append("second")

    bus.subscribe(_first)
    bus.subscribe(_second)
    bus.unsubscribe(_first)
    bus.unsubscribe(_first)

    await bus.publish(_event())
    assert called == ["second"]
