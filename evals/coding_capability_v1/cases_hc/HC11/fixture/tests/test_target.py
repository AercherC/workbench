"""驗證 ClickException 尊重調用者提供的 stderr 流。"""
from contextlib import redirect_stdout
from io import StringIO

from click.exceptions import ClickException


def test_exception_message_uses_supplied_error_stream() -> None:
    stdout = StringIO()
    stderr = StringIO()
    with redirect_stdout(stdout):
        ClickException("problem").show(file=stderr)
    assert stdout.getvalue() == ""
    assert stderr.getvalue() == "Error: problem\n"