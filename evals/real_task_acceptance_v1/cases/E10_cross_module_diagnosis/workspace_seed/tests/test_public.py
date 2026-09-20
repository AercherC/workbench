import unittest

from telemetry.api import handle_event


class TelemetryPublicTests(unittest.TestCase):
    # 功能：从 API 入口暴露底层时间转换错误。
    # 设计：调用链通过 parser/model，异常位置不等于根因位置。
    def test_handle_event_returns_iso_timestamp(self) -> None:
        payload = {
            "name": " deploy ",
            "occurred_at": "2025-01-02T03:04:05+00:00",
        }
        self.assertEqual(
            handle_event(payload),
            {"name": "deploy", "occurred_at": "2025-01-02T03:04:05+00:00"},
        )


if __name__ == "__main__":
    unittest.main()
