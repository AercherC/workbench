"""覆蓋跨年、非閏年和預設日較小的月份解析。"""
from datetime import datetime
from dateutil.parser import parse


def test_month_end_clamp_uses_resolved_calendar() -> None:
    assert parse("Apr 2023", default=datetime(2024, 1, 31)) == datetime(2023, 4, 30)
    assert parse("Feb 2024", default=datetime(2023, 1, 30)) == datetime(2024, 2, 29)
    assert parse("Apr 2023", default=datetime(2024, 1, 15)) == datetime(2023, 4, 15)