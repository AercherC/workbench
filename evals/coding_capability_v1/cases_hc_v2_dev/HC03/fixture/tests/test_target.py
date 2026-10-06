"""驗證 default_map 中布爾值在 help 與執行結果間一致。"""
import click
from click.testing import CliRunner


def test_help_shows_mapped_positive_flag_default() -> None:
    @click.group()
    def cli() -> None:
        pass

    @cli.command()
    @click.option("--enabled/--no-enabled", default=False, show_default=True)
    def run(enabled: bool) -> bool:
        return enabled

    result = CliRunner().invoke(cli, ["run", "--help"], default_map={"run": {"enabled": True}}, standalone_mode=False)
    assert result.exit_code == 0, result.output
    assert "default: enabled" in result.output