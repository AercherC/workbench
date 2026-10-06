"""驗證 multiple 標量默認值的類型推斷與取值。"""
import click


def test_multiple_scalar_default_is_not_inferred_as_composite() -> None:
    option = click.Option(["-c"], multiple=True, default=(1, 2))
    context = click.Context(click.Command("sample"))

    assert option.type == click.INT
    assert option.get_default(context) == (1, 2)