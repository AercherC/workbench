import pytest
from inventory6.codec import dump
from inventory6.model import Stock
from inventory6.service import reserve_many


def test_failures_do_not_mutate_and_dump_is_sorted():
    stocks = {"b": Stock(1), "a": Stock(2)}
    assert [row["sku"] for row in dump(stocks)] == ["a", "b"]
    for requests in ([("a", 3)], [("x", 1)], [("a", True)], [("a", 0)]):
        with pytest.raises(ValueError):
            reserve_many(stocks, requests)
        assert stocks == {"b": Stock(1), "a": Stock(2)}
