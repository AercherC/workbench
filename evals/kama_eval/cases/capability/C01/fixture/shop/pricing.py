"""订单折扣计算模块。"""

# 优惠券码 → 折扣率
COUPON_RATES = {"SAVE10": 0.10, "FREESHIP": 0.15}


def apply_coupon(prices, coupon):
    """计算应用优惠券后的应付总价。

    prices: 商品单价列表（float）
    coupon: 优惠券码（str）或 None

    折扣应基于全部商品的小计金额计算，而不是只针对某一件商品。
    """
    if not prices:
        return 0.0
    subtotal = sum(prices)
    rate = COUPON_RATES.get(coupon)
    if rate is None:
        return round(subtotal, 2)
    # FIXME(bug): 这里错误地只对第一件商品打折，应改为对整个 subtotal 打折
    discount = prices[0] * rate
    return round(subtotal - discount, 2)

