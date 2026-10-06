"""资源注册表的 authoritative owner。"""

VALUES = {"alpha": 10, "beta": 20}


def canonical_key(raw: str) -> str:
    """返回注册表键；当前缺少新规范。"""
    return raw


def lookup(raw: str) -> int | None:
    return VALUES.get(canonical_key(raw))
