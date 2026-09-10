"""订单仓储（与本次问题无关，仅增加上下文体积）。"""

from __future__ import annotations

from shop.model import Order


class OrderStore:
    def __init__(self) -> None:
        self._rows: dict[str, Order] = {}

    def add(self, order: Order) -> Order:
        self._rows[order.id] = order
        return order

    def get(self, order_id: str) -> Order | None:
        return self._rows.get(order_id)

    def ids(self) -> list[str]:
        return list(self._rows)

    def count(self) -> int:
        return len(self._rows)
