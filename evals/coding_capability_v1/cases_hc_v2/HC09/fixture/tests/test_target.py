"""驗證缺失日期字段以已解析年份計算月末。"""
from datetime import datetime
from dateutil.parser import parse


def test_default_day_clamps_against_resolved_year() -> None:
    default = datetime(2024, 1, 31)
    assert parse("Feb 2023", default=default) == datetime(2023, 2, 28)