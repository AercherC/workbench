from versions.parser import parse_version


def test_two_part_version_remains_supported() -> None:
    assert parse_version("1.4") == (1, 4)
