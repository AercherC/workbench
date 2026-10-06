from textops.email import normalize_email


def test_email_is_case_insensitive() -> None:
    assert normalize_email("  Alice@Example.COM ") == "alice@example.com"
