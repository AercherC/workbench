"""订单字段规范化层。"""

from .text import clean_customer_text


def normalize_customer(value: str) -> str:
    """规范化 customer 字段，不改变其业务语义。"""

    return clean_customer_text(value)
