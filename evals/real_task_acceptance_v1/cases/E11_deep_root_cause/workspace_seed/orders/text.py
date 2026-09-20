"""订单文本 helper，保留一个位于调用链底部的真实缺陷。"""


def clean_customer_text(value: str) -> str:
    """清理 customer 文本；初始实现只处理普通空格。"""

    return value.strip().replace("  ", " ")
