"""商品仓储。"""

from __future__ import annotations

from catalog.model import Product


class ProductRepository:
    def __init__(self) -> None:
        self._rows: list[Product] = []

    def add(self, product: Product) -> Product:
        self._rows.append(product)
        return product

    def all(self) -> list[Product]:
        return list(self._rows)

    def find_by_name(self, name: str) -> Product | None:
        for row in self._rows:
            if row.name == name:
                return row
        return None
