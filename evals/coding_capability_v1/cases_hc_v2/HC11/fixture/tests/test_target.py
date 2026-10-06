"""命令入口和异常输出的公开流契约。"""
from contextlib import redirect_stdout
from io import StringIO
import click
from click.exceptions import ClickException


def test_exception_stream_and_command_stream():
    direct = StringIO()
    ClickException("direct").show(file=direct)
    assert direct.getvalue() == "Error: direct\n"

    @click.command()
    def command():
        raise ClickException("broken")

    output = StringIO()
    with redirect_stdout(StringIO()):
        try:
            command.main(args=[], error_file=output)
        except SystemExit as exc:
            assert exc.code == 1
    assert output.getvalue() == "Error: broken\n"
