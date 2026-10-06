from textops.email import normalize_email


def test_surrounding_whitespace_is_removed() -> None:
    assert normalize_email(" user@example.com\n") == "user@example.com"
