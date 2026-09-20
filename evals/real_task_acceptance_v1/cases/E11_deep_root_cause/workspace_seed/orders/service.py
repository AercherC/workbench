"""订单业务层。"""

from .normalizer import normalize_customer


def build_order(payload: dict[str, object]) -> dict[str, object]:
    """组装订单，并把 customer 交给领域规范化层。"""

    return {"customer": normalize_customer(str(payload["customer"]))}
