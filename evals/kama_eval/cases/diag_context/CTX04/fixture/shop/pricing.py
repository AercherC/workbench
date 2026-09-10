"""税费与应付金额计算。"""

from __future__ import annotations

TAX_RATE = 0.07


def tax_cents(subtotal_cents: int, rate: float = TAX_RATE) -> int:
    """按未税金额计算税额（向下取整到分）。"""
    return int(subtotal_cents * rate)


def charge_cents(subtotal_cents: int, shipping_cents: int = 0, rate: float = TAX_RATE) -> int:
    """应付金额 = 未税金额 + 税 + 运费。

    BUG：这里对「已经含税」的金额又计了一次税。
    """
    taxed = subtotal_cents + tax_cents(subtotal_cents, rate)
    return int(taxed + tax_cents(taxed, rate)) + shipping_cents
