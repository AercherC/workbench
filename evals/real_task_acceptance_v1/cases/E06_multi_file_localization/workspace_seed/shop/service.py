"""Order pricing service that consumes the configuration module."""

from .config import default_tax_rate


def total_with_tax(amount: float, rate: float | None = None) -> float:
    """Calculate a rounded total using an explicit or configured tax rate."""

    applied_rate = default_tax_rate() if rate is None else rate
    return round(amount * (1.0 + applied_rate), 2)


def quote(items: list[float]) -> float:
    """Sum item amounts and calculate the total with the default tax rate."""

    return total_with_tax(sum(items))
