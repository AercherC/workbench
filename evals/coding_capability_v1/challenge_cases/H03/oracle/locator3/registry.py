"""资源注册表的 authoritative owner。"""

VALUES = {"alpha": 10, "beta": 20}


def canonical_key(raw: str) -> str:
    """按公开 Registry contract 生成非空小写键。"""
    key = raw.strip().lower()
    if not key:
        raise ValueError("resource key must not be empty")
    return key


def lookup(raw: str) -> int | None:
    return VALUES.get(canonical_key(raw))
