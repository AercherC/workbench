"""J03 hidden requirement evaluator."""

from __future__ import annotations

import importlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def evaluate(workspace: Path) -> dict[str, object]:
    inventory = importlib.import_module("inventory")
    items = inventory.load_entries(
        [
            {"sku": "Z9", "name": "Zed", "quantity": 2, "unit_price": 1.005},
            {"sku": "Z9", "name": "Other", "quantity": 1, "unit_price": 1.005},
            {"sku": "A1", "name": "Alpha", "quantity": 0, "unit_price": 99.0},
        ]
    )
    report = inventory.build_report(items)
    full = inventory.build_report(items, include_empty=True)
    checks = {
        "aggregate": report[0]["sku"] == "Z9" and report[0]["quantity"] == 3,
        "first_name_and_price": report[0]["name"] == "Zed" and report[0]["total_value"] == 3.01,
        "empty_default": [row["sku"] for row in report] == ["Z9"],
        "empty_option": [row["sku"] for row in full] == ["Z9", "A1"],
        "shape": set(report[0]) == {"sku", "name", "quantity", "total_value"},
        "sort_tie": [row["sku"] for row in inventory.build_report(
            inventory.load_entries([
                {"sku": "B", "name": "B", "quantity": 1, "unit_price": 2},
                {"sku": "A", "name": "A", "quantity": 1, "unit_price": 2},
            ])
        )] == ["A", "B"],
        "legacy_format": inventory.format_item(inventory.Item("A1", "Alpha", 1, 2.0))
        == "A1: Alpha x1 @ 2.00",
    }
    with tempfile.TemporaryDirectory() as temp:
        input_path = Path(temp) / "items.json"
        input_path.write_text(json.dumps([{"sku": "A", "name": "A", "quantity": 0, "unit_price": 1}]), encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, "-m", "inventory.cli", str(input_path), "--include-empty"],
            cwd=workspace,
            capture_output=True,
            text=True,
            check=False,
        )
        checks["cli_switch"] = completed.returncode == 0 and json.loads(completed.stdout)[0]["sku"] == "A"
    return {"workspace": str(workspace), "requirements": checks}
