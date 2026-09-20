"""Parse level declarations."""

import re


def parse_level(text: str) -> int:
    """Parse a level declaration from user text."""

    # 种子实现只验证前缀和数字，故意遗漏完整输入边界。
    match = re.match(r"level:(\d+)", text)
    if not match:
        raise ValueError("invalid level")
    return int(match.group(1))
