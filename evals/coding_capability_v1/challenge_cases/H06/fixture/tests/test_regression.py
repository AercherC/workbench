from inventory6.codec import dump
from inventory6.model import Stock


def test_dump_contains_existing_stock_fields():
    assert dump({"a": Stock(1)})[0]["available"] == 1
