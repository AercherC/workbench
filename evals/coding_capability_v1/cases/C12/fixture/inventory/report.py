"""库存汇总。"""

from inventory.model import Item


def summarize(items: list[Item]) -> list[tuple[str, int, float]]:
    """返回 category、总数量、总价值。"""
    rows: dict[str, tuple[int, float]] = {}
    for item in items:
        quantity, value = rows.get(item.category, (0, 0.0))
        rows[item.category] = (quantity + item.quantity, value + item.value)
    return [(category, quantity, value) for category, (quantity, value) in rows.items()]
