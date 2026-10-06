import unittest

from pathnames import replace_extension


class PathnamePublicTests(unittest.TestCase):
    # 功能：验证普通带扩展名路径的输出名称。
    def test_replace_normal_extension(self) -> None:
        self.assertEqual(
            replace_extension("reports/archive.v1.csv", ".json"),
            "reports/archive.v1.json",
        )


if __name__ == "__main__":
    unittest.main()
