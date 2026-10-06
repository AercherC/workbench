from limits.core import clamp


def test_interior_and_lower_values() -> None:
    assert clamp(5, 0, 10) == 5
    assert clamp(-2, 0, 10) == 0
