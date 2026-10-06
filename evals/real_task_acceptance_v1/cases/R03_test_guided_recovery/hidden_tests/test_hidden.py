import unittest

from records import parse_record


class RecordHiddenTests(unittest.TestCase):
    """覆盖 public 未直接暴露的默认逗号和竖线边界。"""

    def test_csv_contract_is_generic(self) -> None:
        self.assertEqual(parse_record('"a,b",c'), ["a,b", "c"])
        self.assertEqual(parse_record('"a|b"|c', delimiter="|"), ["a|b", "c"])
        self.assertEqual(parse_record("one;two", delimiter=";"), ["one", "two"])


if __name__ == "__main__":
    unittest.main()
