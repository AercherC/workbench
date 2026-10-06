from catalog.parser import parse_enabled


def test_boolean_parser_normalizes_case_and_space() -> None:
    assert parse_enabled(" FALSE ") is False
    assert parse_enabled(" True ") is True
