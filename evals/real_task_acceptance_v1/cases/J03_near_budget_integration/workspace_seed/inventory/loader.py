"""Convert JSON-like rows to domain items."""

from collections.abc import Mapping
from typing import Any

from .model import Item


def load_entries(rows: list[Mapping[str, Any]]) -> list[Item]:
    """Load the existing row contract without applying report policy."""

    return [
        Item(
            sku=str(row["sku"]),
            name=str(row["name"]),
            quantity=int(row["quantity"]),
            unit_price=float(row["unit_price"]),
        )
        for row in rows
    ]
