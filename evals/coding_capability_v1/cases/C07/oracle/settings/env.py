"""环境变量解析。"""

import os


def read_text(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def read_bool(name: str, default: bool = False) -> bool:
    """读取常见布尔文本；变量缺失时返回 default。"""
    raw = os.environ.get(name)
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    raise ValueError(f"invalid boolean for {name}: {raw!r}")
