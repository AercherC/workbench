"""输入行加载。"""

from .model import Entry


def load(rows: list[dict]) -> list[Entry]:
    entries = []
    for row in rows:
        amount = int(row["amount"])
        if amount < 0:
            raise ValueError("amount must not be negative")
        entries.append(Entry(amount=amount, currency=str(row["currency"]).strip().upper()))
    return entries
