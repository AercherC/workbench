"""Oracle implementation for the compatible version parser."""

import re

_VERSION_PATTERN = re.compile(r"^v?([0-9]+)\.([0-9]+)$", re.IGNORECASE)


def parse_version(text: str) -> tuple[int, int]:
    """Parse optional-v MAJOR.MINOR input without regressing legacy calls."""

    match = _VERSION_PATTERN.fullmatch(text.strip())
    if not match:
        raise ValueError("invalid version")
    return int(match.group(1)), int(match.group(2))
