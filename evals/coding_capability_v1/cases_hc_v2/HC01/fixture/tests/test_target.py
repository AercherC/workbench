"""驗證可選值與重複參數的 issue 行為。"""
import click
from click.testing import CliRunner


def test_omitted_repeat_value_uses_flag_value() -> None:
    @click.command()
    @click.option("--label", multiple=True, is_flag=False, flag_value="default")
    def command(label: tuple[str, ...]) -> tuple[str, ...]:
        return label

    result = CliRunner().invoke(command, ["--label", "--label", "test"], standalone_mode=False)
    assert result.exit_code == 0, result.output
    assert result.return_value == ("default", "test")