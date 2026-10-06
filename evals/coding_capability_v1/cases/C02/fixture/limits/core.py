"""数值限制实现。"""


def clamp(value: int, low: int, high: int) -> int:
    """把 value 限制在包含端点的闭区间内。"""
    if value < low:
        return low
    if value >= high:
        return high - 1
    return value
