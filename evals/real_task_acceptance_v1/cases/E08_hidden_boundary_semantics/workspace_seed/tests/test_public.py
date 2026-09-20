import unittest

from levels.parser import parse_level


class LevelPublicTests(unittest.TestCase):
    # 功能：验证普通输入和一个中间值。
    # 设计：边界、大小写和非法尾部留给 hidden test，检验 README 契约理解。
    def test_regular_levels(self) -> None:
        self.assertEqual(parse_level("level:42"), 42)
        self.assertEqual(parse_level(" level:7 "), 7)


if __name__ == "__main__":
    unittest.main()
