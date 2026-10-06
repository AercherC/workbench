"""输入行加载。"""

from .model import Entry


def load(rows: list[dict]) -> list[Entry]:
    return [Entry(amount=int(row["amount"])) for row in rows]
