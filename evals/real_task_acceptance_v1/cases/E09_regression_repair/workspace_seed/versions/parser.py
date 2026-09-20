"""Parse legacy-prefixed semantic versions."""


def parse_version(text: str) -> tuple[int, int]:
    """Parse the historical vMAJOR.MINOR form."""

    value = text.strip()
    if not value.startswith("v"):
        raise ValueError("version must start with v")
    parts = value[1:].split(".")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        raise ValueError("invalid version")
    return int(parts[0]), int(parts[1])
