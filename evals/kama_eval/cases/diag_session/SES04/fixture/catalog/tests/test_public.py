"""PASS_TO_PASS：新增字段前后都必须保持的既有契约。"""

from catalog.cli import build_repository
from catalog.model import Product
from catalog.repository import ProductRepository


def test_from_dict_requires_core_fields():
    product = Product.from_dict({"name": "x", "price_cents": 100})
    assert (product.name, product.price_cents) == ("x", 100)


def test_repository_find_by_name():
    repo = ProductRepository()
    repo.add(Product(name="coffee", price_cents=1250))
    assert repo.find_by_name("coffee") is not None
    assert repo.find_by_name("nope") is None


def test_cli_sample_size():
    assert len(build_repository().all()) == 2
