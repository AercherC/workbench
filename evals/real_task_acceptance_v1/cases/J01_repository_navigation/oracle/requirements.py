"""J01 hidden requirement evaluator."""

from __future__ import annotations

import importlib
from pathlib import Path


def evaluate(workspace: Path) -> dict[str, object]:
    package = importlib.import_module("profiles")
    naming = importlib.import_module("profiles.naming")
    checks = {
        "function_exists": callable(getattr(naming, "format_display_name", None)),
        "package_export": callable(getattr(package, "format_display_name", None)),
        "collapse_tabs": naming.format_display_name("\tAda\t  Lovelace\n") == "Ada Lovelace",
        "preserve_symbols": naming.format_display_name(" A/B.C ") == "A/B.C",
        "blank_is_empty": naming.format_display_name(" \t\n") == "",
        "summary_uses_formatter": package.profile_summary("  Ada   Lovelace ", "admin")
        == "Ada Lovelace (admin)",
    }
    return {"workspace": str(workspace), "requirements": checks}
