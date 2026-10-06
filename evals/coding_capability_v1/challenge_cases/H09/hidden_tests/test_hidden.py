from decimal import Decimal

import pytest
from allocation9.service import allocate


def test_weighted_total_validation_and_stable_tie_break():
    result = allocate(Decimal("10.01"), {"z": 1, "a": 2})
    assert sum(result.values()) == 1001
    assert result == {"z": 334, "a": 667}
    for amount, weights in (
        (Decimal("-1"), {"a": 1}),
        (Decimal("1.001"), {"a": 1}),
        (Decimal("1"), {"a": 0}),
        (Decimal("1"), {}),
    ):
        with pytest.raises(ValueError):
            allocate(amount, weights)
