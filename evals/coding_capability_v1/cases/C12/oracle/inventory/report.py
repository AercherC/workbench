"""库存汇总。"""

from inventory.model import Item


def summarize(items: list[Item]) -> list[tuple[str, int, float]]:
    """只汇总 active 商品，并按 category 稳定排序。"""
    rows: dict[str, tuple[int, float]] = {}
    for item in items:
        if not item.active:
            continue
        quantity, value = rows.get(item.category, (0, 0.0))
        rows[item.category] = (quantity + item.quantity, value + item.value)
    return [(category, rows[category][0], rows[category][1]) for category in sorted(rows)]
