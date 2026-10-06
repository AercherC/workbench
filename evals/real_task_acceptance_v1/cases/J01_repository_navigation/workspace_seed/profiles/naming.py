"""Display-name helpers used by the public profiles API."""


def format_display_name(value: str) -> str:
    """Normalize only surrounding whitespace for the initial implementation."""

    return value.strip()


def profile_summary(name: str, role: str = "member") -> str:
    """Return the public one-line profile summary."""

    return f"{format_display_name(name)} ({role})"
