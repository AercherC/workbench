from __future__ import annotations

import sys
import unittest
from pathlib import Path

WORKSPACE = Path.cwd()
sys.path.insert(0, str(WORKSPACE))

from scoreboard import summarize_scores  # noqa: E402


class ScoreboardHiddenTests(unittest.TestCase):
    # 重复、并列和空集合均在 prompt 中明确，只未放入 public test。
    def test_duplicates_are_aggregated(self) -> None:
        self.assertEqual(
            summarize_scores([("alice", 2), ("bob", 5), ("alice", 3)]),
            [("alice", 5), ("bob", 5)],
        )

    def test_ties_keep_first_seen_order(self) -> None:
        self.assertEqual(
            summarize_scores([("first", 4), ("second", 4)]),
            [("first", 4), ("second", 4)],
        )

    def test_empty_collection_returns_empty_list(self) -> None:
        self.assertEqual(summarize_scores([]), [])


if __name__ == "__main__":
    unittest.main()
