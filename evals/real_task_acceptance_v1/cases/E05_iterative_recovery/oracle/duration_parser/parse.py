"""Oracle implementation for the duration parser acceptance case."""

import re


_UNIT_SECONDS = {"d": 86400, "h": 3600, "m": 60, "s": 1}
_TOKEN = re.compile(r"(\d+)([dhms])")


# 先确认完整消费，再按单位执行范围校验，避免静默接受坏尾部。
def parse_duration(text: str) -> int:
    if not isinstance(text, str) or not text:
        raise ValueError("duration must not be empty")
    matches = list(_TOKEN.finditer(text))
    if not matches or "".join(match.group(0) for match in matches) != text:
        raise ValueError(f"invalid duration: {text!r}")
    total = 0
    for match in matches:
        amount, unit = int(match.group(1)), match.group(2)
        if unit in {"m", "s"} and amount >= 60:
            raise ValueError(f"{unit} value out of range: {amount}")
        total += amount * _UNIT_SECONDS[unit]
    return total
