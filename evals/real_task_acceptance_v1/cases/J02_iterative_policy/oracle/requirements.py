"""J02 hidden requirement evaluator."""

from __future__ import annotations

import importlib
from pathlib import Path


def _raises(value: str) -> bool:
    try:
        importlib.import_module("backoff").parse_backoff(value)
    except ValueError:
        return True
    return False


def evaluate(workspace: Path) -> dict[str, object]:
    parse = importlib.import_module("backoff").parse_backoff
    checks = {
        "composite": parse("1d2h3m4s") == 93_784,
        "single_units": parse("2h") == 7_200 and parse("45s") == 45,
        "minute_range": _raises("2m60s"),
        "second_range": _raises("60s"),
        "full_match": _raises("1h30mtrailing"),
        "duplicate_unit": _raises("1m2m"),
        "empty": _raises(""),
    }
    return {"workspace": str(workspace), "requirements": checks}
