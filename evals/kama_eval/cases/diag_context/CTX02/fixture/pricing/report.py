"""文本报表渲染。"""

from __future__ import annotations

from pricing.billing import split_for_bill
from pricing.model import Bill


def render(bill: Bill, people: int) -> str:
    shares = split_for_bill(bill, people)
    lines = [f"total={bill.total_cents()}", f"people={people}"]
    lines.extend(f"- {cents}" for cents in shares)
    return "\n".join(lines)


def render_names(bill: Bill) -> str:
    return ", ".join(bill.names())
