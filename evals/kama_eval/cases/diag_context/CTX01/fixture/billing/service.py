"""报价服务对外入口。"""

from __future__ import annotations

from billing.calc import price_cents


def quote(order: dict) -> dict:
    total = price_cents(order)
    return {
        "order_id": order.get("id"),
        "total_cents": total,
        "display": format_money(total),
    }


def format_money(cents: int) -> str:
    """把分格式化为美元字符串。"""
    return f"{cents / 100:.2f}"
