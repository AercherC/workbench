"""电子邮箱规范化。"""


def normalize_email(value: str) -> str:
    """去除首尾空白，并返回可用于不区分大小写比较的地址。"""
    return value.strip().lower()
