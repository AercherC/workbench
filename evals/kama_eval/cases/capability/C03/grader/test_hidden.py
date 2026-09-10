"""Hidden：坏行必须被跳过而不是抛异常；CLI 端到端统计正确。"""

import io
from contextlib import redirect_stdout
from pathlib import Path

from tools.cli import main
from tools.parser import parse_line

DATA = Path(__file__).resolve().parent / "data" / "sales.csv"


def test_parse_empty_line_returns_none():
    assert parse_line("") is None
    assert parse_line("   ") is None


def test_parse_missing_comma_returns_none():
    # 坏行：整行没有逗号，不能抛异常
    assert parse_line("missing-comma-row") is None


def test_parse_non_numeric_value_returns_none():
    # 坏行：value 不是数字，不能抛异常
    assert parse_line("cherry,not-a-number") is None


def test_parse_good_line_unchanged():
    assert parse_line("apple,10.00") == ("apple", 10.0)


def test_cli_skips_bad_rows_and_totals_valid():
    buf = io.StringIO()
    code = 1
    with redirect_stdout(buf):
        code = main([str(DATA)])
    assert code == 0
    out = buf.getvalue()
    # 只统计合法行：apple 10.00 + 2.50 + 1.00 = 13.50；banana 5.50
    assert "apple=13.50" in out
    assert "banana=5.50" in out
