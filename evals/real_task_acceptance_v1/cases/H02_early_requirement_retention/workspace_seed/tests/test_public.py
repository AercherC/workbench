import unittest

from settings.config import load_settings


class SettingsPublicTests(unittest.TestCase):
    """只覆盖新增字段的公开 happy path；完整约束留给 hidden verifier。"""

    # 功能：验证新增 timeout 配置可以被正常加载
    # 设计：公共用例保持窄范围，让 hidden verifier 检查早期约束和兼容性
    def test_timeout_happy_path(self) -> None:
        settings = load_settings({"host": "api", "timeout_ms": 1000})
        self.assertEqual(settings.timeout_ms, 1000)


if __name__ == "__main__":
    unittest.main()
