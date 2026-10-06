from decimal import Decimal

from allocation9.service import allocate


def test_largest_remainder_allocation():
    assert allocate(Decimal("0.05"), {"b": 1, "a": 1, "c": 1}) == {"b": 2, "a": 2, "c": 1}
