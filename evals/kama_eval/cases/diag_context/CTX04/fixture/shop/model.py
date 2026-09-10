"""订单数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Order:
    id: str
    subtotal_cents: int          # 未税金额
    shipping_cents: int = 0
    items: list[str] = field(default_factory=list)

    def item_count(self) -> int:
        return len(self.items)
