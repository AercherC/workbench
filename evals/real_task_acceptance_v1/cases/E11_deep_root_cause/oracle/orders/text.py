"""Oracle text helper for the deep call-chain case."""

import re

_WHITESPACE = re.compile(r"\s+")


def clean_customer_text(value: str) -> str:
    """去掉边界空白并把连续空白折叠成普通空格。"""

    return _WHITESPACE.sub(" ", value.strip())
