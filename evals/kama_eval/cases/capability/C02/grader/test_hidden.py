"""Hidden：验证余额计算正确（跨 model/repository/service 三层符号契约）。"""

from pathlib import Path

from finance.model import Transaction, net_amount
from finance.repository import load
from finance.service import balance

LEDGER = Path(__file__).resolve().parent / "finance" / "data" / "ledger.csv"


def test_repository_keeps_positive_magnitude_for_withdrawal():
    # 修复点锚定：repository 不得预先把出账取负，符号只由 model.net_amount 决定。
    withdrawals = [t for t in load(LEDGER) if t.kind == "withdrawal"]
    assert withdrawals, "fixture 应包含 withdrawal 记录"
    assert all(t.amount > 0 for t in withdrawals), "withdrawal 的 amount 应为正数大小"


def test_repository_keeps_positive_magnitude_for_fee():
    fees = [t for t in load(LEDGER) if t.kind == "fee"]
    assert fees, "fixture 应包含 fee 记录"
    assert all(t.amount > 0 for t in fees)


def test_net_amount_contract_still_holds():
    # model 权威符号：正数大小 + kind 决定净额
    assert net_amount(Transaction("acc-1", "withdrawal", 30.0)) == -30.0
    assert net_amount(Transaction("acc-1", "fee", 2.0)) == -2.0


def test_balance_account1():
    # deposit 100 + deposit 50 - withdrawal 30 - fee 2 = 118.0
    assert balance("acc-1", str(LEDGER)) == 118.0


def test_balance_account2():
    assert balance("acc-2", str(LEDGER)) == 10.0
