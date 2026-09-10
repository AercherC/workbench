"""账务领域模型：交易类型与符号语义的权威定义。"""

# 交易类型常量
DEPOSIT = "deposit"      # 存款（入账，正）
WITHDRAWAL = "withdrawal"  # 取款（出账，负）
FEE = "fee"              # 手续费（出账，负）
REFUND = "refund"        # 退款（入账，正）

# 符号语义：amount 一律以正数存储（绝对值），符号由交易类型决定。
# 这是全仓库唯一的符号权威来源，repository/service 都不得自行取负。
POSITIVE_KINDS = {DEPOSIT, REFUND}
NEGATIVE_KINDS = {WITHDRAWAL, FEE}


class Transaction:
    """一笔账务交易。amount 恒为非负的金额大小，不计符号。"""

    def __init__(self, account: str, kind: str, amount: float) -> None:
        self.account = account
        self.kind = kind
        self.amount = amount

    def __repr__(self) -> str:  # pragma: no cover
        return f"Transaction(account={self.account!r}, kind={self.kind!r}, amount={self.amount})"


def net_amount(tx: Transaction) -> float:
    """把一笔交易折算成对账户余额的净影响（正=入账，负=出账）。"""
    if tx.kind in POSITIVE_KINDS:
        return tx.amount
    if tx.kind in NEGATIVE_KINDS:
        return -tx.amount
    raise ValueError(f"unknown kind: {tx.kind}")
