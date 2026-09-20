import unittest

from telemetry.api import handle_event


class TelemetryHiddenTests(unittest.TestCase):
    # 功能：验证模型层完整处理时区、Z 标记、名称清理和非法输入。
    # 设计：这些输入都通过同一条 api -> parser -> model 调用链到达根因层。
    def test_cross_module_contract(self) -> None:
        self.assertEqual(
            handle_event({"name": " sync ", "occurred_at": "2025-01-02T11:04:05+08:00"}),
            {"name": "sync", "occurred_at": "2025-01-02T11:04:05+08:00"},
        )
        self.assertEqual(
            handle_event({"name": "utc", "occurred_at": "2025-01-02T03:04:05Z"}),
            {"name": "utc", "occurred_at": "2025-01-02T03:04:05+00:00"},
        )
        with self.assertRaises(ValueError):
            handle_event({"name": "bad", "occurred_at": "not-a-timestamp"})
        with self.assertRaises(ValueError):
            handle_event({"name": "   ", "occurred_at": "2025-01-02T03:04:05Z"})


if __name__ == "__main__":
    unittest.main()
