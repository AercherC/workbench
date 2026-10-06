from inventory6.model import Stock
from inventory6.service import reserve_many


def test_duplicate_skus_aggregate_atomically():
    stocks = {"a": Stock(5), "b": Stock(2)}
    result = reserve_many(stocks, [("a", 2), ("a", 1)])
    assert result["a"] == Stock(2, 3)
    assert stocks["a"] == Stock(5, 0)
