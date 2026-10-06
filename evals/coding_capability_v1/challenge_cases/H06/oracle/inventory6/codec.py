from .model import Stock


def dump(stocks: dict[str, Stock]) -> list[dict]:
    return [
        {"sku": sku, "available": stocks[sku].available, "reserved": stocks[sku].reserved}
        for sku in sorted(stocks)
    ]
