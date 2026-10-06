"""覆蓋 nested alias 路徑的 default_map 傳遞。"""
import click
from click.testing import CliRunner


def test_nested_alias_default_map() -> None:
    root = click.Group("root")
    nested = click.Group("nested")
    leaf = click.Command(
        "leaf", params=[click.Option(["--mode"], default="safe")], callback=lambda mode: mode
    )
    nested.add_command(leaf)
    root.add_command(nested, name="n")
    root.add_command(nested, name="nested")
    defaults = {"n": {"leaf": {"mode": "fast"}}}
    result = CliRunner().invoke(root, ["n", "leaf"], default_map=defaults, standalone_mode=False)
    assert result.exit_code == 0, result.output
    assert result.return_value == "fast"