from __future__ import annotations

from collections.abc import Iterable

from .model import Record


# 计算记录金额总和。
def total_amount(records: Iterable[Record]) -> int:
    return sum(record.amount for record in records)


# 按 owner 汇总金额，种子版本保持首次出现顺序。
def owner_totals(records: Iterable[Record]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for record in records:
        totals[record.owner] = totals.get(record.owner, 0) + record.amount
    return totals
