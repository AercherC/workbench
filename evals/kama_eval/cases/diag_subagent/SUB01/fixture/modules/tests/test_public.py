"""PASS_TO_PASS：与两个 bug 无关的稳定契约。"""

from modules.billing import discount_cents
from modules.shipping import FREE_SHIP_FLOOR_CENTS, SHIPPING_FEE_CENTS, shipping_cents


def test_discount_empty():
    assert discount_cents([], 0.1) == 0


def test_shipping_below_floor():
    assert shipping_cents(5000) == SHIPPING_FEE_CENTS


def test_free_ship_floor_constant():
    assert FREE_SHIP_FLOOR_CENTS == 9900
