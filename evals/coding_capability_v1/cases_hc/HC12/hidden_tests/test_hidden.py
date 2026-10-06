"""確認 help 读取默认值不会预先调用 converter。"""
import click
from click.testing import CliRunner


def test_help_does_not_consume_a_conversion() -> None:
    class CountingType(click.ParamType):
        name = "counted"

        def __init__(self) -> None:
            self.calls = 0

        def convert(self, value: object, param: object, ctx: object) -> object:
            self.calls += 1
            return value

    value_type = CountingType()

    @click.command()
    @click.option("--code", type=value_type, default="alpha", show_default=True)
    def command(code: str) -> str:
        return code

    result = CliRunner().invoke(command, ["--help"])
    assert result.exit_code == 0
    assert "alpha" in result.output
    assert value_type.calls == 0