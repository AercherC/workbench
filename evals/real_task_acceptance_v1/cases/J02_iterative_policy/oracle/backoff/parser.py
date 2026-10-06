"""Oracle backoff parser implementation."""

import re

_TOKEN = re.compile(r"(?P<value>\d+)(?P<unit>[dhms])")
_SECONDS = {"d": 86_400, "h": 3_600, "m": 60, "s": 1}


def parse_backoff(text: str) -> int:
    if not isinstance(text, str) or not text:
        raise ValueError("invalid backoff")
    position = 0
    total = 0
    seen: set[str] = set()
    for match in _TOKEN.finditer(text):
        if match.start() != position:
            raise ValueError("invalid backoff")
        value = int(match.group("value"))
        unit = match.group("unit")
        if unit in seen or (unit in {"m", "s"} and value >= 60):
            raise ValueError("invalid backoff")
        seen.add(unit)
        total += value * _SECONDS[unit]
        position = match.end()
    if position != len(text) or not seen:
        raise ValueError("invalid backoff")
    return total
