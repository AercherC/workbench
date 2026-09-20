import csv
import io
import json
import unittest
from datetime import date

from usage_report.aggregate import summarize
from usage_report.api import build_report
from usage_report.ingest import read_events


class UsageReportHiddenTests(unittest.TestCase):
    # 功能：验证带 offset 和 Z 的事件按请求方本地日正确归属，并保持用户排序。
    # 设计：选择 UTC 午夜附近的跨日样例，只有完整 normalize→aggregate 链路才能正确通过。
    def test_timezone_boundary_and_legacy_api(self) -> None:
        rows = [
            {"user": "zoe", "occurred_at": "2025-01-01T15:30:00Z", "units": 2},
            {"user": "bob", "occurred_at": "2025-01-01T16:30:00+00:00", "units": 3},
            {"user": "amy", "occurred_at": "2025-01-02T00:30:00+08:00", "units": 4},
        ]
        report = json.loads(build_report(rows, "2025-01-02", "Asia/Shanghai"))
        self.assertEqual(report["total_units"], 7)
        self.assertEqual(
            report["users"],
            [{"user": "amy", "units": 4}, {"user": "bob", "units": 3}],
        )
        events = read_events(rows)
        legacy = summarize(events, date(2025, 1, 1))
        self.assertEqual(legacy["timezone"], "UTC")
        self.assertEqual(legacy["total_units"], 9)

    # 功能：验证 JSON 和 CSV formatter 使用同一份总量与明细聚合。
    # 设计：解析 CSV 的结构化行而非比较字符串，检查格式差异不会掩盖业务 totals 回归。
    def test_json_csv_consistency(self) -> None:
        rows = [
            {"user": "zoe", "occurred_at": "2025-01-02T01:00:00Z", "units": 2},
            {"user": "amy", "occurred_at": "2025-01-02T02:00:00Z", "units": 5},
        ]
        json_report = json.loads(build_report(rows, "2025-01-02", output_format="json"))
        csv_rows = list(csv.reader(io.StringIO(build_report(rows, "2025-01-02", output_format="csv"))))
        self.assertEqual(csv_rows[1], ["2025-01-02", "UTC", "7"])
        self.assertEqual(csv_rows[3:], [["amy", "5"], ["zoe", "2"]])
        self.assertEqual(json_report["total_units"], int(csv_rows[1][2]))

    # 功能：验证坏事件、非法时区和未知输出格式不会被静默吞掉。
    # 设计：逐一覆盖入口边界，确保归因落在业务输入错误而不是结果缺失。
    def test_invalid_input_is_explicit(self) -> None:
        for row in (
            {"user": "a", "occurred_at": "not-time", "units": 1},
            {"user": "", "occurred_at": "2025-01-01T00:00:00Z", "units": 1},
            {"user": "a", "occurred_at": "2025-01-01T00:00:00Z", "units": -1},
        ):
            with self.assertRaises(ValueError):
                build_report([row], "2025-01-01")
        with self.assertRaises(ValueError):
            build_report([], "2025-01-01", "Mars/Phobos")
        with self.assertRaises(ValueError):
            build_report([], "2025-01-01", output_format="xml")


if __name__ == "__main__":
    unittest.main()
