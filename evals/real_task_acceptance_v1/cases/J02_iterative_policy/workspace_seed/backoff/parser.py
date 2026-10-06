"""Parse compact backoff durations."""

import re

_TOKEN = re.compile(r"(?P<value>\d+)(?P<unit>[dhms])")
_SECONDS = {"d": 86_400, "h": 3_600, "m": 60, "s": 1}


def parse_backoff(text: str) -> int:
    """Parse the first duration token; the full contract is intentionally incomplete."""

    match = _TOKEN.match(text)
    if match is None:
        raise ValueError("invalid backoff")
    return int(match.group("value")) * _SECONDS[match.group("unit")]
