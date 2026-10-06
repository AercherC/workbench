from decimal import ROUND_FLOOR, Decimal


def allocate(amount: Decimal, weights: dict[str, int]) -> dict[str, int]:
    if amount < 0 or amount.as_tuple().exponent < -2:
        raise ValueError("amount must be non-negative cents")
    if not weights or any(type(weight) is not int or weight <= 0 for weight in weights.values()):
        raise ValueError("weights must be positive integers")
    cents = int(amount * 100)
    total_weight = sum(weights.values())
    exact = {key: Decimal(cents) * weight / total_weight for key, weight in weights.items()}
    result = {
        key: int(value.to_integral_value(rounding=ROUND_FLOOR)) for key, value in exact.items()
    }
    remainder = cents - sum(result.values())
    order = sorted(weights, key=lambda key: (-(exact[key] - result[key]), key))
    for key in order[:remainder]:
        result[key] += 1
    return result
