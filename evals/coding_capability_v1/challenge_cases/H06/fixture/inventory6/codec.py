from .model import Stock


def dump(stocks: dict[str, Stock]) -> list[dict]:
    return [
        {"sku": sku, "available": stock.available, "reserved": stock.reserved}
        for sku, stock in stocks.items()
    ]
