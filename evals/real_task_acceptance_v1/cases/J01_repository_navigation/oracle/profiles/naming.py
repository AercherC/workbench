"""Oracle display-name implementation."""

import re


def format_display_name(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def profile_summary(name: str, role: str = "member") -> str:
    return f"{format_display_name(name)} ({role})"
