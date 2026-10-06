"""確認合法 ISO 時間和 AM/PM 值仍可解析。"""
from datetime import timedelta
from dateutil.parser import parse


def test_valid_timestamp_and_ampm_are_preserved() -> None:
    parsed = parse("2017-01-01T23:58:39.239769+03:00")
    assert parsed.utcoffset() == timedelta(hours=3)
    assert (parsed.hour, parsed.minute, parsed.second) == (23, 58, 39)
    assert parse("10:30 PM").hour == 22