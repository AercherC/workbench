import unittest

from configuration import Config, parse_config


class ConfigurationPublicTests(unittest.TestCase):
    # 功能：验证普通配置的字段能够按文本格式转换。
    def test_normal_configuration(self) -> None:
        self.assertEqual(
            parse_config(
                "timeout=30\nretries=2\nendpoint=https://api.example.test\n"
            ),
            Config(timeout=30, retries=2, endpoint="https://api.example.test"),
        )


if __name__ == "__main__":
    unittest.main()
