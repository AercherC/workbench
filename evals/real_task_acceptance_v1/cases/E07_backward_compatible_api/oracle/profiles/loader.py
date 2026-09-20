"""Oracle implementation of the backward-compatible profile loader."""

import json
from pathlib import Path
from typing import Any

_STRICT_FIELDS = frozenset({"name", "enabled", "retries"})


def load_profile(path: str | Path, strict: bool = False) -> dict[str, Any]:
    """Load a profile while preserving permissive legacy calls."""

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if strict:
        unknown = set(payload) - _STRICT_FIELDS
        if unknown:
            raise ValueError(f"unknown profile fields: {sorted(unknown)}")
    return payload
