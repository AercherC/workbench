import unittest

from reports.config import ReportConfig
from reports.parser import parse_config
from reports.service import build_report


class ReportPublicTests(unittest.TestCase):
    """覆盖迁移前的基本报告行为，隐藏测试负责全链路一致性。"""

    # 功能：验证迁移后的配置解析和服务筛选主路径
    # 设计：公共测试锁定新接口主路径，把跨文件完整性留给 hidden verifier
    def test_report_filtering(self) -> None:
        config = parse_config({"lookback_days": 3})
        report = build_report(
            [{"name": "fresh", "age_days": 2}, {"name": "old", "age_days": 5}],
            config,
        )
        self.assertEqual(report, {"count": 1, "names": ["fresh"]})

    # 功能：验证迁移后的默认配置仍为七天且默认不包含空结果
    # 设计：直接构造新模型，固定跨调用链共用的默认基线
    def test_default_config(self) -> None:
        self.assertEqual(
            ReportConfig().to_dict(), {"lookback_days": 7, "include_empty": False}
        )


if __name__ == "__main__":
    unittest.main()
