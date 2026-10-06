"""確認顯式 composite 類型的重複默認值保留 tuple 結構。"""
import click


def test_explicit_composite_multiple_default() -> None:
    option = click.Option(["-p"], type=(int, str), multiple=True, default=[(2, "two")])
    context = click.Context(click.Command("sample"))

    assert option.get_default(context) == ((2, "two"),)