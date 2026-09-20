import unittest

from shop.config import default_tax_rate
from shop.service import quote, total_with_tax


class PricingHiddenTests(unittest.TestCase):
    # 功能：验证修复的是默认配置，而不是只在服务入口硬编码结果。
    # 设计：同时检查配置、显式覆盖、多项合计和小数舍入。
    def test_default_configuration_is_shared(self) -> None:
        self.assertEqual(default_tax_rate(), 0.20)
        self.assertEqual(total_with_tax(50.0), 60.0)
        self.assertEqual(total_with_tax(50.0, rate=0.10), 55.0)
        self.assertEqual(quote([10.0, 20.0, 0.01]), 36.01)


if __name__ == "__main__":
    unittest.main()
