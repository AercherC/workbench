from __future__ import annotations

import sys
import unittest
from pathlib import Path

WORKSPACE = Path.cwd()
sys.path.insert(0, str(WORKSPACE))

from pathnames import replace_extension  # noqa: E402


class PathnameHiddenTests(unittest.TestCase):
    # 无扩展名行为已在 prompt 中明确，只未放入 public test。
    def test_missing_extension_is_appended(self) -> None:
        self.assertEqual(replace_extension("README", "json"), "README.json")

    def test_parent_path_is_preserved(self) -> None:
        self.assertEqual(
            replace_extension("exports/2026/report", ".txt"),
            "exports/2026/report.txt",
        )


if __name__ == "__main__":
    unittest.main()
