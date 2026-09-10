"""商品数据结构。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Product:
    name: str
    price_cents: int

    @classmethod
    def from_dict(cls, data: dict) -> "Product":
        return cls(name=str(data["name"]), price_cents=int(data["price_cents"]))

    def to_dict(self) -> dict:
        return {"name": self.name, "price_cents": self.price_cents}
