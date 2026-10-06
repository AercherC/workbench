from decimal import Decimal

from allocation9.service import allocate


def test_zero_amount_is_preserved():
    assert allocate(Decimal("0.00"), {"a": 1}) == {"a": 0}
