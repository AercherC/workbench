"""账目条目数据结构（model 层）。

当前存储单位：amount（美元 float）。迁移目标：以 amount_cents（整数分）存储，
并保留 amount（美元 float）作为只读兼容属性。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Entry:
    id: str
    amount: float

    @property
    def amount_cents(self) -> int:
        return int(round(self.amount * 100))

    @classmethod
    def from_row(cls, row: dict) -> "Entry":
        # 当前实现只认旧格式（amount 美元 float）
        return cls(id=str(row["id"]), amount=float(row["amount"]))
