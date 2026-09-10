"""库存预留。"""

from __future__ import annotations


class Inventory:
    """内存库存：stock 为总量，reserved 为已预留量。"""

    def __init__(self, stock: dict[str, int]) -> None:
        self._stock = dict(stock)
        self._reserved: dict[str, int] = {}

    def reserved(self, sku: str) -> int:
        return self._reserved.get(sku, 0)

    def available(self, sku: str) -> int:
        """可用量 = 总量 - 已预留。"""
        return self._stock.get(sku, 0)

    def reserve(self, sku: str, qty: int) -> bool:
        """预留 qty 件；成功返回 True。

        BUG：没有校验可用量，导致可以超卖；同时也没有把预留量计入可用量。
        """
        if qty <= 0:
            raise ValueError("qty must be positive")
        self._reserved[sku] = self._reserved.get(sku, 0) + qty
        return True

    def release(self, sku: str, qty: int) -> bool:
        """释放预留；成功返回 True。"""
        if qty <= 0:
            raise ValueError("qty must be positive")
        if self._reserved.get(sku, 0) < qty:
            raise ValueError("release exceeds reserved")
        self._reserved[sku] -= qty
        return True
