import unittest

from levels.parser import parse_level


class LevelHiddenTests(unittest.TestCase):
    # 功能：覆盖 README 中未全部公开的边界语义。
    # 设计：大小写、空白、数值边界和非法尾部共同阻止样例特判。
    def test_complete_contract(self) -> None:
        self.assertEqual(parse_level("  LEVEL:0  "), 0)
        self.assertEqual(parse_level("Level:100"), 100)
        for invalid in ("", "   ", "level:", "level:-1", "level:101"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    parse_level(invalid)

        for invalid in ("level:42oops", "level:42 extra", "levels:42"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    parse_level(invalid)


if __name__ == "__main__":
    unittest.main()
