from limits.core import clamp


def test_value_above_upper_bound_is_clamped() -> None:
    assert clamp(99, 3, 10) == 10
