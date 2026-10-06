"""仍被旧调用方使用的兼容 helper。"""


def canonical_key(raw: str) -> str:
    """兼容层必须保留输入大小写。"""
    return raw.strip()
