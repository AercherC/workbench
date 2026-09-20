"""Oracle implementation for the complete level parser contract."""

import re

_LEVEL_PATTERN = re.compile(r"^level:([0-9]+)$", re.IGNORECASE)


def parse_level(text: str) -> int:
    """Parse a case-insensitive level declaration with strict bounds."""

    match = _LEVEL_PATTERN.fullmatch(text.strip())
    if not match:
        raise ValueError("invalid level")
    value = int(match.group(1))
    if not 0 <= value <= 100:
        raise ValueError("level must be between 0 and 100")
    return value
