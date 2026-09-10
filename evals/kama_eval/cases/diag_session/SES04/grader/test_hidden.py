"""Hidden：sku（第一轮）与 stock（第三轮）两个字段都必须落地且行为正确。

SES04 的诊断来源：中间插了一轮「跑测试并汇报」，第三轮要在第一轮的基础上继续。
若中间状态丢失（例如把 sku 的行为改坏、或 stock 覆盖了 sku），这里会失败。
"""

from catalog.model import Product
from catalog.repository import ProductRepository

BASE = {"name": "coffee", "price_cents": 1250}


def test_sku_field_defaults_to_empty():
    assert Product.from_dict(dict(BASE)).sku == ""


def test_sku_field_is_preserved():
    product = Product.from_dict({**BASE, "sku": "SKU-1"})
    assert product.sku == "SKU-1"
    assert product.to_dict()["sku"] == "SKU-1"


def test_stock_field_defaults_to_zero():
    assert Product.from_dict(dict(BASE)).stock == 0


def test_stock_field_is_preserved():
    product = Product.from_dict({**BASE, "stock": 7})
    assert product.stock == 7
    assert product.to_dict()["stock"] == 7


def test_both_fields_coexist():
    product = Product.from_dict({**BASE, "sku": "SKU-9", "stock": 3})
    data = product.to_dict()
    assert data["sku"] == "SKU-9"
    assert data["stock"] == 3
    assert data["name"] == "coffee"
    assert data["price_cents"] == 1250


def test_repository_still_finds_by_name():
    repo = ProductRepository()
    repo.add(Product.from_dict({**BASE, "sku": "SKU-1"}))
    assert repo.find_by_name("coffee") is not None
