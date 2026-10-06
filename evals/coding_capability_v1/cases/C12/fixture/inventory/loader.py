"""CSV 库存加载。"""

import csv
from pathlib import Path

from inventory.model import Item


def load_items(path: Path) -> list[Item]:
    with path.open(encoding="utf-8", newline="") as handle:
        return [
            Item(
                name=row["name"],
                category=row["category"],
                quantity=row["quantity"],  # type: ignore[arg-type]
                unit_price=float(row["unit_price"]),
                active=row["active"] == "yes",
            )
            for row in csv.DictReader(handle)
        ]
