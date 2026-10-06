from .model import Stock


def reserve_many(stocks: dict[str, Stock], requests: list[tuple[str, int]]) -> dict[str, Stock]:
    totals = {}
    for sku, quantity in requests:
        if type(quantity) is not int or quantity <= 0:
            raise ValueError("quantity must be a positive integer")
        if sku not in stocks:
            raise ValueError("unknown sku")
        totals[sku] = totals.get(sku, 0) + quantity
    if any(quantity > stocks[sku].available for sku, quantity in totals.items()):
        raise ValueError("insufficient stock")
    result = dict(stocks)
    for sku, quantity in totals.items():
        stock = stocks[sku]
        result[sku] = Stock(stock.available - quantity, stock.reserved + quantity)
    return result
