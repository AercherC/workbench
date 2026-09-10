"""本地缓存辅助（非幂等 TTL 的权威来源）。

DEFAULT_TTL 只被本文件的调试辅助函数使用，不参与生产路径。
"""

DEFAULT_TTL = 3600


def debug_ttl() -> int:
    """仅用于本地调试打印。"""
    return DEFAULT_TTL
