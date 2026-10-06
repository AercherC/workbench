import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from inventory import Item, build_report, format_item, load_entries


class PublicInventoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = [
            {"sku": "B2", "name": "Bolt", "quantity": 2, "unit_price": 5.25},
            {"sku": "A1", "name": "Adapter", "quantity": 1, "unit_price": 20.0},
            {"sku": "B2", "name": "Bolt", "quantity": 1, "unit_price": 5.25},
            {"sku": "C3", "name": "Cable", "quantity": 0, "unit_price": 9.99},
        ]

    def test_aggregation_sorting_and_empty_filter(self) -> None:
        entries = load_entries(self.rows)
        self.assertEqual(
            build_report(entries),
            [
                {"sku": "A1", "name": "Adapter", "quantity": 1, "total_value": 20.0},
                {"sku": "B2", "name": "Bolt", "quantity": 3, "total_value": 15.75},
            ],
        )

    def test_include_empty_and_legacy_format(self) -> None:
        report = build_report(load_entries(self.rows), include_empty=True)
        self.assertEqual(report[-1]["sku"], "C3")
        self.assertEqual(format_item(Item("A1", "Adapter", 1, 20.0)), "A1: Adapter x1 @ 20.00")

    def test_cli_integration(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "items.json"
            path.write_text(json.dumps(self.rows), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-m", "inventory.cli", str(path), "--include-empty"],
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(result.returncode, 0)
        payload = json.loads(result.stdout)
        self.assertEqual([row["sku"] for row in payload], ["A1", "B2", "C3"])


if __name__ == "__main__":
    unittest.main()
