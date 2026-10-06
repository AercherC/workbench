"""库存模型。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Item:
    name: str
    category: str
    quantity: int
    unit_price: float
    active: bool

    @property
    def value(self) -> float:
        return self.quantity * self.unit_price
