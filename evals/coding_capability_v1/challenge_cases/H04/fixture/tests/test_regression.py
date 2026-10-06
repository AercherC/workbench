from policy4.service import authorize


def test_no_match_remains_denied():
    assert authorize([], "user", "read") is False
