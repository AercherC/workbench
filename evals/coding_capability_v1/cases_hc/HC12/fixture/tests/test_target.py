"""驗證執行默認值時 custom ParamType 只轉換一次。"""
import click
from click.testing import CliRunner


class CountingType(click.ParamType):
    name = "counted"

    def __init__(self) -> None:
        self.calls: list[object] = []

    def convert(self, value: object, param: object, ctx: object) -> object:
        self.calls.append(value)
        return value


def test_default_is_converted_once_when_command_runs() -> None:
    value_type = CountingType()

    @click.command()
    @click.option("--code", type=value_type, default="alpha")
    def command(code: str) -> str:
        return code

    result = CliRunner().invoke(command, standalone_mode=False)
    assert result.exit_code == 0, result.output
    assert result.return_value == "alpha"
    assert value_type.calls == ["alpha"]