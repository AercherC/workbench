"""折扣计算。"""

from __future__ import annotations


def discount_cents(prices: list[int], rate: float) -> int:
    """按整单小计打折。

    BUG：只对第一件商品打折。
    """
    if not prices:
        return 0
    return int(prices[0] * rate)
