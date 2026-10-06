import pytest
from locator1.api import resolve


def test_case_and_empty_boundaries():
    assert resolve("BeTa") == 20
    with pytest.raises(ValueError):
        resolve("   ")
