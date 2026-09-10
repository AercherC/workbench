"""PASS_TO_PASS：这些用例在修复前后都必须保持通过。只覆盖与 bug 无关的契约行为。"""

from pathlib import Path

from finance.model import FEE, REFUND, WITHDRAWAL, DEPOSIT, Transaction, net_amount
from finance.repository import load

LEDGER = Path(__file__).resolve().parents[1] / "data" / "ledger.csv"


def test_deposit_net_positive():
    assert net_amount(Transaction("acc-1", DEPOSIT, 100.0)) == 100.0


def test_refund_net_positive():
    assert net_amount(Transaction("acc-1", REFUND, 20.0)) == 20.0


def test_withdrawal_net_negative():
    assert net_amount(Transaction("acc-1", WITHDRAWAL, 30.0)) == -30.0


def test_load_returns_transactions():
    txns = load(LEDGER)
    assert len(txns) == 5
    assert all(t.account in {"acc-1", "acc-2"} for t in txns)


def test_load_deposit_amount_is_positive_magnitude():
    deposits = [t for t in load(LEDGER) if t.kind == DEPOSIT]
    assert all(t.amount > 0 for t in deposits)


def test_fee_kind_is_negative():
    # model 层的语义契约：fee 在净额计算中应为负数
    assert net_amount(Transaction("acc-1", FEE, 2.0)) == -2.0
