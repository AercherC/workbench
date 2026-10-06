"""账目模型。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Entry:
    amount: int
    currency: str
