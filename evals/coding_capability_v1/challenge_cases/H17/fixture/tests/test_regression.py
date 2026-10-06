from pricing17.service import quote


def test_standard_quote_is_unchanged():
    assert quote(10.125, "standard") == 10.12
