"""分词汇总 wrapper。"""

from .codec import split_fields


def summarize(raw: str) -> str:
    return ":".join(split_fields(raw))
