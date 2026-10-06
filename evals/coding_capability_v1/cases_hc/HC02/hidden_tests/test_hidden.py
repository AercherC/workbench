"""覆蓋字符串默認值和命令行值的復合解析。"""
import click
from click.testing import CliRunner


def test_scalar_multiple_defaults_and_explicit_values() -> None:
    @click.command()
    @click.option("--tag", multiple=True, default=("a", "b"))
    def command(tag: tuple[str, ...]) -> tuple[str, ...]:
        return tag

    runner = CliRunner()
    assert runner.invoke(command, standalone_mode=False).return_value == ("a", "b")
    assert runner.invoke(command, ["--tag", "c"], standalone_mode=False).return_value == ("c",)