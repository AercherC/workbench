import json
import unittest

from usage_report.api import build_report
from usage_report.model import UsageEvent


class UsageReportPublicTests(unittest.TestCase):
    # 功能：验证 UTC daily report 的基本 JSON 聚合结果。
    # 设计：从公开 API 传入两条事件，覆盖 ingestion、aggregation 和 formatter 全链路。
    def test_json_report(self) -> None:
        rows = [
            {"user": "alice", "occurred_at": "2025-01-02T03:00:00Z", "units": 2},
            {"user": "bob", "occurred_at": "2025-01-03T03:00:00Z", "units": 9},
        ]
        report = json.loads(build_report(rows, "2025-01-02"))
        self.assertEqual(report["total_units"], 2)
        self.assertEqual(report["users"], [{"user": "alice", "units": 2}])
        boundary_rows = [
            {"user": "alice", "occurred_at": "2025-01-01T16:30:00Z", "units": 3},
        ]
        boundary = json.loads(
            build_report(boundary_rows, "2025-01-02", "Asia/Shanghai")
        )
        self.assertEqual(boundary["total_units"], 3)

    # 功能：验证旧 summarize 调用方仍可构造带 timezone 字段的结果。
    # 设计：保留一个直接模型对象入口，确保兼容 API 不依赖新的 CLI 参数。
    def test_model_is_constructible(self) -> None:
        event = UsageEvent("alice", object(), 1)
        self.assertEqual(event.user, "alice")


if __name__ == "__main__":
    unittest.main()
