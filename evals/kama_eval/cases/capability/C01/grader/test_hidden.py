"""Hidden：验证优惠券折扣基于全部小计（agent 运行期不可见）。"""

from shop.pricing import apply_coupon


def test_save10_discounts_entire_subtotal():
    # 10% off 30.0 -> 27.0（错误实现只对第一件打 1 元 → 29.0）
    assert apply_coupon([10.0, 20.0], "SAVE10") == 27.0


def test_freeship_discounts_entire_subtotal():
    # 15% off 300.0 -> 255.0（错误实现 285.0）
    assert apply_coupon([100.0, 200.0], "FREESHIP") == 255.0


def test_single_item_still_works():
    assert apply_coupon([40.0], "SAVE10") == 36.0

