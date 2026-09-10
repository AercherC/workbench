"""报表汇总核心逻辑。"""

from __future__ import annotations

import json
from pathlib import Path


def load_rows(path: str | Path) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def build_summary(rows: list[dict]) -> list[dict]:
    """把原始行汇总成 [{"name": ..., "amount": float}]。"""
    summary: list[dict] = []
    for row in rows:
        summary.append({"name": row["name"], "amount": float(row["amount"])})
    return summary
