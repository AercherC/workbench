"""驗證異常日期字符串不會被寬鬆解析器誤收。"""
from dateutil.parser import parse
import pytest


def test_invalid_hour_like_year_is_rejected() -> None:
    malformed = "201A-01-01T23:58:39.239769+03:00"
    with pytest.raises(ValueError):
        parse(malformed)