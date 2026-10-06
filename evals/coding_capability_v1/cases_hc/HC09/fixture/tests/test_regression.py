"""確認明確提供的日期不会受缺失字段补全路径影响。"""
from datetime import datetime
from dateutil.parser import parse


def test_explicit_day_is_preserved() -> None:
    assert parse("Feb 29 2024", default=datetime(2023, 1, 31)) == datetime(2024, 2, 29)
    assert parse("Feb 12 2023", default=datetime(2024, 1, 31)) == datetime(2023, 2, 12)
