"""PASS_TO_PASS：正常行的解析行为，修复前后都必须保持。"""

from tools.parser import parse_line


def test_parse_good_line():
    assert parse_line("apple,10.00") == ("apple", 10.0)


def test_parse_whitespace_stripped():
    assert parse_line("  banana , 5.50 ") == ("banana", 5.5)


def test_parse_value_negative():
    assert parse_line("refund,-3.25") == ("refund", -3.25)
