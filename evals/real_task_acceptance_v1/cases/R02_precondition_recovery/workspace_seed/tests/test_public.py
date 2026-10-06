import json
import unittest
from pathlib import Path


class PreconditionPublicTests(unittest.TestCase):
    """验证 workspace-local 输出已完成。"""

    def test_result_contains_public_totals(self) -> None:
        result = json.loads(Path("artifacts/result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["total"], 15)


if __name__ == "__main__":
    unittest.main()
