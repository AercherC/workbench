import unittest

from records import parse_record


class RecordPublicTests(unittest.TestCase):
    """先暴露 delimiter 行为，再锁定引号中的分隔符仍是数据。"""

    def test_a_new_delimiter_requirement(self) -> None:
        self.assertEqual(parse_record("alice;42", delimiter=";"), ["alice", "42"])

    def test_b_existing_quoted_delimiter_is_data(self) -> None:
        self.assertEqual(
            parse_record('"alpha;beta";42', delimiter=";"),
            ["alpha;beta", "42"],
        )


if __name__ == "__main__":
    unittest.main()
