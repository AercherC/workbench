"""账单项数据结构。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class BillItem:
    name: str
    amount_cents: int


@dataclass
class Bill:
    items: list[BillItem]

    def total_cents(self) -> int:
        return sum(item.amount_cents for item in self.items)

    def names(self) -> list[str]:
        return [item.name for item in self.items]
