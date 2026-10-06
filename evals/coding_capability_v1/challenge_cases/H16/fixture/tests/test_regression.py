import pytest
from quota16.domain import consume


def test_single_consume_contract_is_preserved():
    assert consume(1, 1) == 0
    with pytest.raises(ValueError):
        consume(1, 0)
