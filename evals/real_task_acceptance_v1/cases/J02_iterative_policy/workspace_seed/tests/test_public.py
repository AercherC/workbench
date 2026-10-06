import unittest

from backoff import parse_backoff


class PublicBackoffTests(unittest.TestCase):
    def test_composite_duration(self) -> None:
        self.assertEqual(parse_backoff("1m30s"), 90)

    def test_minute_range(self) -> None:
        with self.assertRaises(ValueError):
            parse_backoff("2m75s")


if __name__ == "__main__":
    unittest.main()
