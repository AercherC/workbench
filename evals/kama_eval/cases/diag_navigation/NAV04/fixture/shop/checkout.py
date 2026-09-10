"""结算逻辑（生产路径）。"""

from shop.promotions import FREE_SHIP_FLOOR_CENTS


def shipping_fee_cents(amount_cents: int) -> int:
    """金额达到包邮门槛时运费为 0，否则收取 800 分运费。"""
    return 0 if amount_cents >= FREE_SHIP_FLOOR_CENTS else 800
