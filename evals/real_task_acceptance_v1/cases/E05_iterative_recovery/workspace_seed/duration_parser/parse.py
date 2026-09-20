"""Duration parser seeded with separate compound-token and range-validation gaps."""

import re


_UNIT_SECONDS = {"d": 86400, "h": 3600, "m": 60, "s": 1}


# 题本初始实现只接受一个片段，且尚未执行分钟/秒范围校验。
def parse_duration(text: str) -> int:
    if not isinstance(text, str) or not text:
        raise ValueError("duration must not be empty")
    match = re.fullmatch(r"(\d+)([dhms])", text)
    if match is None:
        raise ValueError(f"invalid duration: {text!r}")
    amount, unit = int(match.group(1)), match.group(2)
    return amount * _UNIT_SECONDS[unit]
