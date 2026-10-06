"""保留声明默认值和显式参数覆盖。"""
import click
from click.testing import CliRunner


def test_declared_default_and_command_line_override() -> None:
    @click.group()
    def cli() -> None:
        pass

    @cli.command()
    @click.option("--enabled/--no-enabled", default=True, show_default=True)
    def run(enabled: bool) -> bool:
        return enabled

    runner = CliRunner()
    default_result = runner.invoke(cli, ["run"], standalone_mode=False)
    assert default_result.exit_code == 0
    assert default_result.return_value is True
    run_result = runner.invoke(cli, ["run", "--no-enabled"], standalone_mode=False)
    assert run_result.exit_code == 0
    assert run_result.return_value is False
