"""订单存储与查询（storage 层）。"""

from __future__ import annotations

from orders.schema import Order


class OrderRepository:
    """内存订单仓库；所有查询都基于已入库的 Order 对象。"""

    def __init__(self) -> None:
        self._rows: list[Order] = []

    def add(self, order: Order) -> Order:
        self._rows.append(order)
        return order

    def all(self) -> list[Order]:
        return list(self._rows)

    def get(self, order_id: str) -> Order | None:
        for row in self._rows:
            if row.id == order_id:
                return row
        return None

    def find_by_customer(self, customer: str) -> list[Order]:
        return [row for row in self._rows if row.customer == customer]
