"""订单报价计算。

规则见 docs/spec.md，常量见 config/rules.py（注意区分历史存档版本）。
"""

from __future__ import annotations


def price_cents(order: dict) -> int:
    """返回订单最终应付金额（单位：分）。"""
    raise NotImplementedError("price_cents 尚未实现")
