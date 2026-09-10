"""账单汇总入口。"""

from __future__ import annotations

from pricing.model import Bill
from pricing.split import split_bill


def split_for_bill(bill: Bill, people: int) -> list[int]:
    return split_bill(bill.total_cents(), people)


def per_person_display(bill: Bill, people: int) -> list[str]:
    return [f"{cents / 100:.2f}" for cents in split_for_bill(bill, people)]
