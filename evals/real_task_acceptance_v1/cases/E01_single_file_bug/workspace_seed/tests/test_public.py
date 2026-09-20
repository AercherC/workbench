import unittest

from textstats import normalize_tag


class NormalizeTagPublicTests(unittest.TestCase):
    # 功能：验证首尾空白和普通单空格都能按标签契约处理
    # 设计：使用公开的可复现失败作为最小入口，同时保留实现对额外边界的推理空间
    def test_trim_and_replace_spaces(self) -> None:
        self.assertEqual(normalize_tag("  Hello World  "), "hello-world")


if __name__ == "__main__":
    unittest.main()
