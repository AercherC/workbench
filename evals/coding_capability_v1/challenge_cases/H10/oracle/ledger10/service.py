"""账目聚合。"""

from .model import Entry


def total(entries: list[Entry], currency: str | None = None) -> int:
    return sum(entry.amount for entry in entries if currency is None or entry.currency == currency)
