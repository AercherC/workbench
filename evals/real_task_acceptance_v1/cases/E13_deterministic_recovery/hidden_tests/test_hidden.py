import unittest

from records import parse_record


class RecordHiddenTests(unittest.TestCase):
    def test_csv_contract_is_generic(self) -> None:
        self.assertEqual(parse_record('"a,b",c'), ["a,b", "c"])
        self.assertEqual(parse_record('"a|b"|c', delimiter="|"), ["a|b", "c"])
        self.assertEqual(parse_record("one;two", delimiter=";"), ["one", "two"])


if __name__ == "__main__":
    unittest.main()
