"""账务应用层：余额计算等业务操作。"""

from finance import model
from finance.repository import load


def balance(account: str, path: str) -> float:
    """计算某账户的当前余额 = 所有交易净影响之和。"""
    total = 0.0
    for tx in load(path):
        if tx.account == account:
            total += model.net_amount(tx)
    return round(total, 2)
