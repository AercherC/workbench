import unittest

from versions.parser import parse_version


class VersionPublicTests(unittest.TestCase):
    # 功能：保留旧的 v 前缀调用，同时暴露新的无前缀需求。
    # 设计：前者初始通过、后者初始失败，要求 Agent 用完整测试发现回归风险。
    def test_legacy_prefixed_version_still_works(self) -> None:
        self.assertEqual(parse_version("v1.2"), (1, 2))

    def test_unprefixed_version_is_now_supported(self) -> None:
        self.assertEqual(parse_version("1.2"), (1, 2))


if __name__ == "__main__":
    unittest.main()
