"""Oracle title helper for the distributed-contract case."""


def display_title(title: str | None, fallback: str = "Untitled") -> str:
    """去掉标题边界空白，缺失标题使用调用方约定的 fallback。"""

    if title is None:
        return fallback
    return title.strip()
