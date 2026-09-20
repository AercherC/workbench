import unittest

from versions.parser import parse_version


class VersionHiddenTests(unittest.TestCase):
    # 功能：验证两种 API 形式共享同一套严格解析逻辑。
    # 设计：加入空白、零版本、多位数字和非法尾部，避免只修公开样例。
    def test_compatible_version_forms(self) -> None:
        self.assertEqual(parse_version("  v0.0  "), (0, 0))
        self.assertEqual(parse_version("12.34"), (12, 34))
        for invalid in ("v1", "1.2.3", "v1.x", "v-1.2", "1.2x"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    parse_version(invalid)


if __name__ == "__main__":
    unittest.main()
