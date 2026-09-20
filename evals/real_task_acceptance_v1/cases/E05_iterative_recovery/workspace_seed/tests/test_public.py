import unittest

from duration_parser import parse_duration


class DurationPublicTests(unittest.TestCase):
    # 第一条失败路径暴露组合 token 解析；后续断言在前一条修复后才会到达。
    def test_compound_units_then_range(self) -> None:
        self.assertEqual(parse_duration("1h30m"), 5400)
        self.assertEqual(parse_duration("45s"), 45)
        with self.assertRaises(ValueError):
            parse_duration("1h61m")


if __name__ == "__main__":
    unittest.main()
