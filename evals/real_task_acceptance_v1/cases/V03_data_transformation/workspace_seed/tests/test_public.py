import unittest

from scoreboard import summarize_scores


class ScoreboardPublicTests(unittest.TestCase):
    # 功能：验证普通、无重复得分按分数降序输出。
    def test_normal_scores_are_sorted(self) -> None:
        self.assertEqual(
            summarize_scores([("alice", 8), ("bob", 3), ("carol", 1)]),
            [("alice", 8), ("bob", 3), ("carol", 1)],
        )


if __name__ == "__main__":
    unittest.main()
