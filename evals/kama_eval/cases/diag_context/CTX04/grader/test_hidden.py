"""Hidden：重复计税必须消除，且运费只计一次。

CTX04 的诊断来源：需要同时看 model（subtotal 未税）、pricing（重复计税）、
checkout（调用方）与 tests，才能确定正确金额；只改一处会留下残余错误。
"""

from shop.model import Order
from shop.checkout import checkout
from shop.pricing import charge_cents


def test_charge_is_subtotal_plus_single_tax():
    # 100.00 未税 → 税 700 → 10700，运费另计
    assert charge_cents(10000) == 10700


def test_charge_adds_shipping_once():
    assert charge_cents(10000, 800) == 11500


def test_checkout_end_to_end():
    order = Order(id="o-1", subtotal_cents=10000, shipping_cents=800, items=["a"])
    result = checkout(order)
    assert result["total_cents"] == 11500
    assert result["subtotal_cents"] == 10000
    assert result["shipping_cents"] == 800


def test_no_double_tax():
    # 重复计税会得到 10000 + 700 + 749 = 11449
    assert charge_cents(10000) != 11449


def test_zero_subtotal_has_no_tax():
    assert charge_cents(0) == 0
    assert charge_cents(0, 800) == 800
