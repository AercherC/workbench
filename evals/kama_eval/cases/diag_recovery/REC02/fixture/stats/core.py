"""平均值计算。"""

from __future__ import annotations


def average(values: list[float]) -> float:
    """返回算术平均值。

    BUG：空列表会触发 ZeroDivisionError；约定是返回 0.0。
    """
    return sum(values) / len(values)
