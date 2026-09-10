"""命令行入口：打印商品列表。"""

from __future__ import annotations

from catalog.model import Product
from catalog.repository import ProductRepository

SAMPLE = [
    {"name": "coffee", "price_cents": 1250},
    {"name": "tea", "price_cents": 900},
]


def build_repository() -> ProductRepository:
    repo = ProductRepository()
    for row in SAMPLE:
        repo.add(Product.from_dict(row))
    return repo


def main(argv: list[str] | None = None) -> int:
    for product in build_repository().all():
        print(f"name={product.name} price={product.price_cents}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
