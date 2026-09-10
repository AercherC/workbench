"""订单计费：计算含服务费的总金额。"""

# 本地"历史遗留"费率常量——已被 settings.SERVICE_FEE_RATE 取代，应删除并引用权威值。
# FIXME: 这里仍在使用旧费率，导致收费与公司规定不一致。
_STALE_SERVICE_FEE_RATE = 0.10


def total_with_fee(items_total: float) -> float:
    """订单小计 + 服务费。服务费费率应以 settings.SERVICE_FEE_RATE 为准。"""
    return round(items_total * (1 + _STALE_SERVICE_FEE_RATE), 2)
