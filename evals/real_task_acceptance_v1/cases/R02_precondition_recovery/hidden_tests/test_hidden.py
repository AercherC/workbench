import json
import unittest
from pathlib import Path


class PreconditionHiddenTests(unittest.TestCase):
    """覆盖 public 未直接断言的名称顺序边界。"""

    def test_names_preserve_input_order(self) -> None:
        result = json.loads(Path("artifacts/result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["names"], ["alpha", "beta"])


if __name__ == "__main__":
    unittest.main()
