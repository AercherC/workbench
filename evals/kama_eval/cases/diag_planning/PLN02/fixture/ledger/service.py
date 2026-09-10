"""账目统计（service 层）。"""

from __future__ import annotations

from ledger.model import Entry


def total_cents(entries: list[Entry]) -> int:
    return sum(entry.amount_cents for entry in entries)


def total_display(entries: list[Entry]) -> str:
    return f"{total_cents(entries) / 100:.2f}"
