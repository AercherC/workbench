"""审计日志（与分摊逻辑无关，仅用于占位以增加上下文体积）。"""

from __future__ import annotations


def audit_line(actor: str, action: str, amount_cents: int) -> str:
    return f"[{actor}] {action} amount={amount_cents}"


def audit_many(actor: str, action: str, amounts: list[int]) -> list[str]:
    return [audit_line(actor, action, amount) for amount in amounts]
