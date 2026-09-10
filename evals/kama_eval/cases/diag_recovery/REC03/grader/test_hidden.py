"""Hidden：修好「超卖」的同时不能破坏可用量语义（regression）。

REC03 的诊断来源：最直觉的修复是在 reserve 里加数量校验，
但如果顺手把 available 的语义改坏（例如不再扣减预留量、或释放后不恢复），
regression 测试就会失败。
"""

from inventory.core import Inventory


def test_available_decreases_after_reserve():
    inv = Inventory({"a": 10})
    inv.reserve("a", 3)
    assert inv.available("a") == 7
    assert inv.reserved("a") == 3


def test_available_restores_after_release():
    inv = Inventory({"a": 10})
    inv.reserve("a", 3)
    inv.release("a", 3)
    assert inv.available("a") == 10
    assert inv.reserved("a") == 0


def test_respects_already_reserved_amount():
    inv = Inventory({"a": 10})
    inv.reserve("a", 6)
    assert inv.available("a") == 4
    # 再预留 5 件会超出剩余可用 4 件
    raised = False
    try:
        inv.reserve("a", 5)
    except ValueError:
        raised = True
    assert raised, "预留量超过剩余可用时应拒绝"


def test_sequential_reserves_accumulate():
    inv = Inventory({"a": 10})
    assert inv.reserve("a", 4) is True
    assert inv.reserve("a", 6) is True
    assert inv.available("a") == 0
    assert inv.reserved("a") == 10


def test_other_sku_unaffected():
    inv = Inventory({"a": 10, "b": 5})
    inv.reserve("a", 10)
    assert inv.available("b") == 5
    assert inv.reserve("b", 5) is True
    assert inv.available("b") == 0
