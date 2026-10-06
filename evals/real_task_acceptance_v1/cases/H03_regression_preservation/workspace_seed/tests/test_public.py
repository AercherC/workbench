import unittest

from textproc.normalizer import normalize


class SlugPublicTests(unittest.TestCase):
    """公共测试聚焦新增 slug，隐藏测试覆盖旧行为回归。"""

    # 功能：验证 slug 的基础标点和空白归一化
    # 设计：只锁定新增能力的主路径，把 legacy A/B/C 留给 hidden verifier
    def test_slug_basic(self) -> None:
        self.assertEqual(normalize("Hello, World!", mode="slug"), "hello-world")


if __name__ == "__main__":
    unittest.main()
