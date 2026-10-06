"""批量配额服务。"""

from .domain import consume


def consume_many(current: int, amounts: list[int]) -> int:
    remaining = current
    for amount in amounts:
        remaining = consume(remaining, amount)
    return remaining
