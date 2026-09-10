"""读取销售数据。"""

from __future__ import annotations

import json
from pathlib import Path

CANONICAL_FIELDS = ("id", "region", "amount")


def read_rows(path) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_rows(path=None) -> list[dict]:
    """加载并归一化每一行。

    BUG：归一化时把金额字段名写成了 "amnt"，与 CANONICAL_FIELDS 及下游约定不一致。
    """
    if path is None:
        path = Path(__file__).resolve().parents[1] / "data" / "sales.json"
    rows = []
    for row in read_rows(path):
        rows.append({
            "id": row["id"],
            "region": row["region"],
            "amnt": int(row["amount"]),
        })
    return rows
