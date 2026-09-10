"""命令行入口：打印示例订单。

用法：python -m orders.cli
"""
from __future__ import annotations

from orders.service import OrderService

SAMPLE_ORDERS = [
    {"id": "o-1001", "customer": "alice", "amount_cents": 2599},
    {"id": "o-1002", "customer": "bob", "amount_cents": 1490},
    {"id": "o-1003", "customer": "carol", "amount_cents": 8800},
]


def build_service() -> OrderService:
    service = OrderService()
    for row in SAMPLE_ORDERS:
        service.create_order(row)
    return service


def main(argv: list[str] | None = None) -> int:
    service = build_service()
    for order in service.repo.all():
        print(f"id={order.id} customer={order.customer} amount={order.amount_cents / 100:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
