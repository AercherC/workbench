"""公开测试（PASS_TO_PASS + 目标 bug）：预留不能超卖。"""

import pytest

from inventory.core import Inventory


def test_initial_available():
    inv = Inventory({"a": 10})
    assert inv.available("a") == 10
    assert inv.reserved("a") == 0


def test_reserve_rejects_non_positive():
    inv = Inventory({"a": 10})
    with pytest.raises(ValueError):
        inv.reserve("a", 0)


def test_release_rejects_over_release():
    inv = Inventory({"a": 10})
    inv.reserve("a", 3)
    with pytest.raises(ValueError):
        inv.release("a", 5)


def test_reserve_cannot_exceed_stock():
    inv = Inventory({"a": 2})
    with pytest.raises(ValueError):
        inv.reserve("a", 5)


def test_unknown_sku_has_zero_available():
    assert Inventory({}).available("zzz") == 0
