from decimal import Decimal


def allocate(amount: Decimal, weights: dict[str, int]) -> dict[str, int]:
    cents = int(amount * 100)
    each = cents // len(weights)
    return {key: each for key in weights}
