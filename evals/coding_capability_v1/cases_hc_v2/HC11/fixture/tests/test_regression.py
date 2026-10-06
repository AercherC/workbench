"""保留异常消息格式，不重复覆盖输出流缺陷。"""
from click.exceptions import ClickException


def test_exception_message_format_is_preserved() -> None:
    error = ClickException("failure")
    assert error.format_message() == "failure"
    assert str(error) == "failure"
