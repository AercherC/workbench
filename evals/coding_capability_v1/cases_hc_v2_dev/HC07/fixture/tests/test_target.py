"""驗證別名調用時路徑級 default_map 能到達命令。"""
import click
from click.testing import CliRunner


def make_cli() -> click.Group:
    cli = click.Group("cli")
    command = click.Command(
        "compress",
        params=[click.Option(["--level"], default="built-in")],
        callback=lambda level: level,
    )
    cli.add_command(command, name="fast")
    cli.add_command(command, name="compress")
    return cli


def test_alias_receives_defaults_for_invocation_name() -> None:
    result = CliRunner().invoke(make_cli(), ["fast"], default_map={"fast": {"level": "alias"}}, standalone_mode=False)
    assert result.exit_code == 0, result.output
    assert result.return_value == "alias"