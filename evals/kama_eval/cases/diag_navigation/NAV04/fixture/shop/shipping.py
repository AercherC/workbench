"""配送方式（注意：这里的门槛是另一个概念）。"""

# 次日达服务门槛（不是包邮门槛）
EXPRESS_SHIP_THRESHOLD_CENTS = 19900


def is_express_eligible(amount_cents: int) -> bool:
    return amount_cents >= EXPRESS_SHIP_THRESHOLD_CENTS
