"""业务入口。"""

from __future__ import annotations

from retryflow.client import Transport, send


def place_order(transport: Transport, order: dict) -> dict:
    """下单：当前实现只调用一次。"""
    return send(transport, order)
