"""公开查询包装。"""

from .registry import lookup


def resolve(raw: str) -> int | None:
    return lookup(raw)
