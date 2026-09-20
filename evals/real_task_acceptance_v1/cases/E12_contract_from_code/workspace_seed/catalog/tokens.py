"""搜索 token helper。"""


def normalize_terms(value: str) -> list[str]:
    """按空白切分并统一为小写，保留 helper 的既有规则。"""

    return value.lower().split()
