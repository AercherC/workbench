import pytest
from quota16.batch import consume_many


def test_valid_batch_and_strict_integer_validation():
    amounts = [2, 3]
    assert consume_many(10, amounts) == 5
    assert amounts == [2, 3]
    with pytest.raises(ValueError):
        consume_many(10, [True])
