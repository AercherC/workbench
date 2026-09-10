"""销售报表渲染。"""

from __future__ import annotations

from pipeline.loader import load_rows


def total_cents(rows: list[dict]) -> int:
    return sum(row["amount"] for row in rows)


def build_report(path=None) -> str:
    rows = load_rows(path)
    lines = [f"rows={len(rows)}", f"total={total_cents(rows)}"]
    for row in rows:
        lines.append(f"- {row['region']}: {row['amount']}")
    return "\n".join(lines)
