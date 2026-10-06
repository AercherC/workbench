"""价格计算服务。"""


def quote(amount: float, tier: str) -> float:
    if tier == "premium":
        return round(amount * 0.8 + 2, 2)
    return round(amount, 2)
