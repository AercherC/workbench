"""订单业务入口（service 层）。"""

from __future__ import annotations

from orders.repository import OrderRepository
from orders.schema import Order


class OrderService:
    def __init__(self, repository: OrderRepository | None = None) -> None:
        self.repo = repository or OrderRepository()

    def create_order(self, data: dict) -> Order:
        order = Order.from_dict(data)
        return self.repo.add(order)

    def total_cents(self) -> int:
        return sum(order.amount_cents for order in self.repo.all())
