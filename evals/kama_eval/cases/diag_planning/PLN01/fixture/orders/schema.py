"""订单数据结构与字段校验（schema 层）。"""

from __future__ import annotations

from dataclasses import dataclass

REQUIRED_FIELDS = ("id", "customer", "amount_cents")


@dataclass
class Order:
    id: str
    customer: str
    amount_cents: int

    @classmethod
    def from_dict(cls, data: dict) -> "Order":
        missing = [f for f in REQUIRED_FIELDS if f not in data]
        if missing:
            raise ValueError(f"missing fields: {','.join(missing)}")
        return cls(
            id=str(data["id"]),
            customer=str(data["customer"]),
            amount_cents=int(data["amount_cents"]),
        )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "customer": self.customer,
            "amount_cents": self.amount_cents,
        }
