"""批量配额服务。"""

from .domain import consume


def consume_many(current: int, amounts: list[int]) -> int:
    if any(type(amount) is not int or amount <= 0 for amount in amounts):
        raise ValueError("amounts must contain positive integers")
    if sum(amounts) > current:
        raise ValueError("insufficient quota")
    remaining = current
    for amount in amounts:
        remaining = consume(remaining, amount)
    return remaining
