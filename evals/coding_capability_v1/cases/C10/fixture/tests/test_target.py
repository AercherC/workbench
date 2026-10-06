from versions.parser import parse_version


def test_three_part_version() -> None:
    assert parse_version("2.10.3") == (2, 10, 3)
