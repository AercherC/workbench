"""覆蓋正負映射、help 文本和 default_map 來源。"""
import click
from click.testing import CliRunner


def test_mapped_false_and_explicit_positive() -> None:
    @click.group()
    def cli() -> None:
        pass

    @cli.command()
    @click.option("--enabled/--no-enabled", default=True, show_default=True)
    def run(enabled: bool) -> bool:
        return enabled

    runner = CliRunner()
    help_result = runner.invoke(cli, ["run", "--help"], default_map={"run": {"enabled": False}}, standalone_mode=False)
    assert "default: no-enabled" in help_result.output
    result = runner.invoke(
        cli,
        ["run", "--enabled"],
        default_map={"run": {"enabled": False}},
        standalone_mode=False,
    )
    assert result.exit_code == 0
    assert result.return_value is True
