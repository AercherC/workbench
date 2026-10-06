from __future__ import annotations

import sys
import unittest
from pathlib import Path

WORKSPACE = Path.cwd()
sys.path.insert(0, str(WORKSPACE))

from configuration import Config, parse_config  # noqa: E402


class ConfigurationHiddenTests(unittest.TestCase):
    # 这些边界均已在 prompt 的业务契约中明确，只未放入 public test。
    def test_zero_timeout_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse_config("timeout=0\n")

    def test_negative_retries_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            parse_config("retries=-1\n")

    def test_unknown_fields_are_ignored(self) -> None:
        self.assertEqual(
            parse_config("timeout=5\nfuture_flag=on\n"),
            Config(timeout=5, retries=0, endpoint="https://example.test"),
        )


if __name__ == "__main__":
    unittest.main()
