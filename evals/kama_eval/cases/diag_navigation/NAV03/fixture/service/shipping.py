"""物流信息（注意：这里的天数是另一个概念）。"""

# 预计送达天数（不是自动确认收货天数）
DELIVERY_ETA_DAYS = 3


def eta_days() -> int:
    return DELIVERY_ETA_DAYS
