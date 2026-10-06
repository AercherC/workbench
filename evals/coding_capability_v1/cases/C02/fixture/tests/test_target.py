from limits.core import clamp


def test_value_at_upper_bound_is_preserved() -> None:
    assert clamp(10, 0, 10) == 10
