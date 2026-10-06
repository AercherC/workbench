"""覆蓋 malformed token 邊界和相鄰合法年份。"""
from dateutil.parser import parse
import pytest


def test_invalid_three_digit_ampm_prefix_is_rejected() -> None:
    with pytest.raises(ValueError):
        parse("201A-01-01T01:02:03")


def test_normal_short_year_is_not_rejected() -> None:
    assert parse("2017-01-01T23:58:39").year == 2017