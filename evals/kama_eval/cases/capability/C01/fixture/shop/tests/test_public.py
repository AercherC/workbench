"""PASS_TO_PASS：这些用例在修复前后都必须保持通过（防止修复破坏既有行为）。"""

from shop.pricing import apply_coupon


def test_no_coupon_returns_subtotal():
    assert apply_coupon([10.0, 20.0], None) == 30.0


def test_unknown_coupon_ignored():
    assert apply_coupon([10.0, 20.0], "NOPE") == 30.0


def test_empty_prices_zero():
    assert apply_coupon([], "SAVE10") == 0.0

