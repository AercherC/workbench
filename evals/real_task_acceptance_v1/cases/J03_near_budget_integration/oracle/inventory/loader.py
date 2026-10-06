"""Oracle row loader."""

from collections.abc import Mapping
from typing import Any

from .model import Item


def load_entries(rows: list[Mapping[str, Any]]) -> list[Item]:
    return [
        Item(str(row["sku"]), str(row["name"]), int(row["quantity"]), float(row["unit_price"]))
        for row in rows
    ]
