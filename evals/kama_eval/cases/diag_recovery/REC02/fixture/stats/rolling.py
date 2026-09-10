"""滚动窗口均值。"""

from __future__ import annotations

from stats.core import average


def rolling_average(values: list[float], window: int) -> list[float]:
    if window <= 0:
        raise ValueError("window must be positive")
    return [average(values[i:i + window]) for i in range(len(values) - window + 1)]
