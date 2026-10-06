import json
import unittest
from pathlib import Path


class ReportHiddenTests(unittest.TestCase):
    """覆盖 public 未直接断言的 active ID 语义。"""

    def test_active_ids_are_filtered_in_input_order(self) -> None:
        report = json.loads(Path("report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["active_ids"], ["r-1"])


if __name__ == "__main__":
    unittest.main()
