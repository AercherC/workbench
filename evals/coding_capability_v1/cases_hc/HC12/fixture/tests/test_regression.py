"""保留顯式 argv 與 default_map 的單次轉換。"""
import click
from click.testing import CliRunner


def run_with(value: str, args: list[str], default_map: dict[str, str] | None = None) -> tuple[object, list[object]]:
    class TrackingType(click.ParamType):
        name = "tracking"

        def __init__(self) -> None:
            self.calls: list[object] = []

        def convert(self, value: object, param: object, ctx: object) -> object:
            self.calls.append(value)
            return value

    value_type = TrackingType()

    @click.command()
    @click.option("--code", type=value_type, default=value)
    def command(code: str) -> str:
        return code

    result = CliRunner().invoke(command, args, default_map=default_map, standalone_mode=False)
    return result, value_type.calls


def test_explicit_and_mapped_values_are_converted_once() -> None:
    explicit, explicit_calls = run_with("alpha", ["--code", "beta"])
    mapped, mapped_calls = run_with("alpha", [], {"code": "gamma"})
    assert explicit.exit_code == 0 and explicit.return_value == "beta"
    assert explicit_calls == ["beta"]
    assert mapped.exit_code == 0 and mapped.return_value == "gamma"
    assert mapped_calls == ["gamma"]