from pathlib import Path

from inventory.loader import load_items
from inventory.report import summarize


def test_loader_types_and_inactive_items() -> None:
    items = load_items(Path("data/items.csv"))
    assert all(isinstance(item.quantity, int) for item in items)
    assert summarize(items) == [
        ("furniture", 2, 50.0),
        ("office", 15, 25.0),
    ]
