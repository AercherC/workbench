import unittest

from shop.service import quote


class PricingPublicTests(unittest.TestCase):
    # 功能：从服务层入口暴露默认配置错误。
    # 设计：测试只指向调用方，避免把真正配置文件直接提示给 Agent。
    def test_quote_uses_project_default_tax(self) -> None:
        self.assertEqual(quote([100.0]), 120.0)


if __name__ == "__main__":
    unittest.main()
