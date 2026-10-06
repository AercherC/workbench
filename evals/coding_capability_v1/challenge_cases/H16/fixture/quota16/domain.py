"""配额领域规则。"""


def consume(current: int, amount: int) -> int:
    if amount <= 0 or amount > current:
        raise ValueError("invalid amount")
    return current - amount
