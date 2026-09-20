"""Pricing configuration used by the service layer."""


def default_tax_rate() -> float:
    """Return the configured default tax rate."""

    # 种子中的默认值故意错误，调用方本身并不是问题根源。
    return 0.0
