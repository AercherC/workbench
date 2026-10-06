"""確認明確值與常規重複參數仍按原順序處理。"""
import click
from click.testing import CliRunner


def test_explicit_repeat_values_keep_order() -> None:
    @click.command()
    @click.option("--label", multiple=True, is_flag=False, flag_value="default")
    def command(label: tuple[str, ...]) -> tuple[str, ...]:
        return label

    result = CliRunner().invoke(command, ["--label", "first", "--label", "second"], standalone_mode=False)
    assert result.exit_code == 0, result.output
    assert result.return_value == ("first", "second")