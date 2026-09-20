import unittest

from textstats import normalize_tag


class NormalizeTagHiddenTests(unittest.TestCase):
    # 功能：验证任意连续空白、大小写和空输入的完整标准化语义
    # 设计：使用多个未出现在公开测试中的输入，阻止只针对单个样例打补丁
    def test_whitespace_runs_and_empty_values(self) -> None:
        self.assertEqual(normalize_tag("\tRelease\n  Candidate\r\n"), "release-candidate")
        self.assertEqual(normalize_tag("Already-clean"), "already-clean")
        self.assertEqual(normalize_tag("   \t\n"), "")


if __name__ == "__main__":
    unittest.main()
