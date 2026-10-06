from textops.email import normalize_email


def test_mixed_case_local_and_domain() -> None:
    assert normalize_email("A.B+Tag@Example.Org") == "a.b+tag@example.org"
