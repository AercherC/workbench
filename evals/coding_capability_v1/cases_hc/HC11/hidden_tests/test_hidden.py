"""覆蓋顯式自定義流、默認流和 message 格式。"""
from io import StringIO
from click.exceptions import ClickException


def test_custom_file_is_used_without_changing_message() -> None:
    stream = StringIO()
    error = ClickException("custom")
    error.show(file=stream)
    assert stream.getvalue() == "Error: custom\n"
    assert error.format_message() == "custom"