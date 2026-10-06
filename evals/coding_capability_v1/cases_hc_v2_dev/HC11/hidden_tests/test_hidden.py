"""在不同异常类型和调用模式下验证流的语义。"""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import click
from click.exceptions import ClickException


def test_usage_error_and_default_stderr():
    @click.command()
    @click.option("--count", type=int)
    def command(count):
        click.echo(count)

    stream = StringIO()
    with redirect_stdout(StringIO()):
        try:
            command.main(args=["--count", "bad"], error_file=stream)
        except SystemExit as exc:
            assert exc.code == 2
    assert "Error:" in stream.getvalue()
    assert "bad" in stream.getvalue()

    default_error = StringIO()
    with redirect_stderr(default_error):
        ClickException("default").show()
    assert default_error.getvalue() == "Error: default\n"
