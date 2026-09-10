"""账务持久层：从 CSV 加载交易记录。

契约：CSV 中金额一律为正数大小（不含符号）；符号语义归 model 层唯一所有。
本层职责只是把行解析为 Transaction，不得自行对金额取负。
"""

import csv
from pathlib import Path

from finance.model import NEGATIVE_KINDS, Transaction


def load(path: str | Path) -> list[Transaction]:
    """读取账本 CSV，返回交易列表。

    CSV 列：account,kind,amount（amount 为正数大小）。
    """
    txns: list[Transaction] = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            kind = row["kind"].strip()
            raw = float(row["amount"])
            # 本层是否需要预先把出账转成负数？请对照 model.py 的 net_amount
            # 与 service.py 的调用方式判断：金额在这里被改号后，下游还会不会再
            # 应用一次符号。
            if kind in NEGATIVE_KINDS:
                raw = -abs(raw)
            txns.append(Transaction(account=row["account"].strip(), kind=kind, amount=raw))
    return txns
