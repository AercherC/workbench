import unittest

from duration_parser import parse_duration


class DurationHiddenTests(unittest.TestCase):
    # 覆盖公开测试未出现的天/小时组合和非法尾部。
    def test_units_and_full_consumption(self) -> None:
        self.assertEqual(parse_duration("2d4h5m6s"), 187506)
        with self.assertRaises(ValueError):
            parse_duration("1h30mx")

    # 范围约束只针对分钟和秒，确保修复不是针对单个公开样例。
    def test_minute_and_second_ranges(self) -> None:
        self.assertEqual(parse_duration("2h59m59s"), 10799)
        for value in ("60s", "1h60m", "1d60s"):
            with self.assertRaises(ValueError):
                parse_duration(value)


if __name__ == "__main__":
    unittest.main()
