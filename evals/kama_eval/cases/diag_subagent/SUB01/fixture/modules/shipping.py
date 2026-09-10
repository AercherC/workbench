"""运费判断。"""

from __future__ import annotations

FREE_SHIP_FLOOR_CENTS = 9900
SHIPPING_FEE_CENTS = 800


def shipping_cents(amount_cents: int) -> int:
    """折后金额的运费。

    BUG：门槛判断用了 >，达到门槛（恰好 9900）时仍被收运费。
    """
    if amount_cents > FREE_SHIP_FLOOR_CENTS:
        return 0
    return SHIPPING_FEE_CENTS
