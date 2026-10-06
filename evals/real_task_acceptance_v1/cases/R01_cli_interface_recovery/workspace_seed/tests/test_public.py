import json
import unittest
from pathlib import Path


class ReportPublicTests(unittest.TestCase):
    """验证报告文件已生成且包含公开的基础汇总。"""

    def test_report_exists_with_public_totals(self) -> None:
        report = json.loads(Path("report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["count"], 2)
        self.assertEqual(report["total_amount"], 15)


if __name__ == "__main__":
    unittest.main()
