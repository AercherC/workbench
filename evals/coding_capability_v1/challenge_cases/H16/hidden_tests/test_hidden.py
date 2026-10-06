import pytest
from quota16.batch import consume_many


def test_batch_validation_is_atomic_and_strict():
    for amounts in ([3, 3], [1, 0], [True]):
        original = list(amounts)
        with pytest.raises(ValueError):
            consume_many(5, amounts)
        assert amounts == original
