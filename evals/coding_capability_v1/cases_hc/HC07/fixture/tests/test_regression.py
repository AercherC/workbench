"""確認規範名稱和顯式命令行值仍保持優先級。"""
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


def test_canonical_name_and_explicit_value() -> None:
    runner = CliRunner()
    canonical = runner.invoke(
        make_cli(), ["compress"],
        default_map={"compress": {"level": "canonical"}},
        standalone_mode=False,
    )
    assert canonical.exit_code == 0
    assert canonical.return_value == "canonical"
    explicit = runner.invoke(
        make_cli(), ["fast", "--level", "manual"],
        default_map={"fast": {"level": "alias"}},
        standalone_mode=False,
    )
    assert explicit.exit_code == 0
    assert explicit.return_value == "manual"
