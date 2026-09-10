"""结算入口。"""

from __future__ import annotations

from shop.model import Order
from shop.pricing import charge_cents


def checkout(order: Order) -> dict:
    total = charge_cents(order.subtotal_cents, order.shipping_cents)
    return {
        "order_id": order.id,
        "subtotal_cents": order.subtotal_cents,
        "shipping_cents": order.shipping_cents,
        "total_cents": total,
    }
