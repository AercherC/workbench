"""Oracle inventory report implementation."""

from collections.abc import Iterable
from typing import Any

from .model import Item


def format_item(item: Item) -> str:
    return f"{item.sku}: {item.name} x{item.quantity} @ {item.unit_price:.2f}"


def build_report(entries: Iterable[Item], *, include_empty: bool = False) -> list[dict[str, Any]]:
    grouped: dict[str, Item] = {}
    quantities: dict[str, int] = {}
    for item in entries:
        if item.sku not in grouped:
            grouped[item.sku] = item
            quantities[item.sku] = 0
        quantities[item.sku] += item.quantity
    rows: list[dict[str, Any]] = []
    for sku, first in grouped.items():
        quantity = quantities[sku]
        if quantity == 0 and not include_empty:
            continue
        rows.append(
            {
                "sku": sku,
                "name": first.name,
                "quantity": quantity,
                "total_value": round(quantity * first.unit_price, 2),
            }
        )
    return sorted(rows, key=lambda row: (-row["total_value"], row["sku"]))
