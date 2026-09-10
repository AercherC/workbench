"""PASS_TO_PASS：与重复计税无关的稳定契约。"""

from shop.model import Order
from shop.orders import OrderStore
from shop.pricing import tax_cents


def test_tax_cents_uses_rate():
    assert tax_cents(1000) == 70
    assert tax_cents(1000, 0.1) == 100


def test_order_model():
    order = Order(id="o-1", subtotal_cents=1000, items=["a", "b"])
    assert order.item_count() == 2
    assert order.shipping_cents == 0


def test_order_store():
    store = OrderStore()
    store.add(Order(id="o-1", subtotal_cents=1000))
    assert store.count() == 1
    assert store.ids() == ["o-1"]
    assert store.get("nope") is None
