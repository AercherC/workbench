"""Inventory aggregation and legacy line formatting."""

from collections.abc import Iterable
from typing import Any

from .model import Item


def format_item(item: Item) -> str:
    """Keep the pre-existing human-readable item format stable."""

    return f"{item.sku}: {item.name} x{item.quantity} @ {item.unit_price:.2f}"


def build_report(entries: Iterable[Item], *, include_empty: bool = False) -> list[dict[str, Any]]:
    """Return the inventory report; implementation is intentionally incomplete."""

    return []
