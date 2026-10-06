"""覆蓋省略值連續出現及短選項邊界。"""
import click
from click.testing import CliRunner


def test_consecutive_omitted_values_and_explicit_tail() -> None:
    @click.command()
    @click.option("-l", "--label", multiple=True, is_flag=False, flag_value="fallback")
    def command(label: tuple[str, ...]) -> tuple[str, ...]:
        return label

    result = CliRunner().invoke(command, ["-l", "-l", "x", "-l"], standalone_mode=False)
    assert result.exit_code == 0, result.output
    assert result.return_value == ("fallback", "x", "fallback")