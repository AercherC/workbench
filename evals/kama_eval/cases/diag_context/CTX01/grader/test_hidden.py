"""Hidden：报价必须同时满足分散在 docs/spec.md 与 config/rules.py 的规则。

CTX01 的诊断来源：信息分散在 4 处（spec / rules / service / 示例），
任何单一文件都不足以得出正确实现。
"""

from billing.calc import price_cents


def test_coupon_beats_discount_for_just_above_threshold():
    # 199.00 会员：折扣 1592 → 18308；满减 2000 → 17900；取满减
    assert price_cents({"id": "o1", "amount_cents": 19900, "member": True}) == 17900


def test_discount_beats_coupon_for_large_order():
    # 300.00 会员：折扣 2400 → 27600；满减 2000 → 28000；取折扣
    assert price_cents({"id": "o2", "amount_cents": 30000, "member": True}) == 27600


def test_non_member_gets_coupon_only():
    assert price_cents({"id": "o3", "amount_cents": 19900, "member": False}) == 17900


def test_shipping_added_below_floor():
    # 50.00 非会员：无满减 → 5000；折后 5000 < 9900 → +800
    assert price_cents({"id": "o4", "amount_cents": 5000, "member": False}) == 5800


def test_shipping_waived_at_or_above_floor():
    assert price_cents({"id": "o5", "amount_cents": 9900, "member": False}) == 9900


def test_discount_is_truncated_not_rounded():
    # 123.45 会员：12345 * 0.92 = 11357.4 → 截断 11357（>= 9900 免运费）
    assert price_cents({"id": "o6", "amount_cents": 12345, "member": True}) == 11357


def test_no_stacking_of_discount_and_coupon():
    # 若叠加：19900 - 1592 - 2000 = 16308；正确应为 17900
    assert price_cents({"id": "o7", "amount_cents": 19900, "member": True}) != 16308
