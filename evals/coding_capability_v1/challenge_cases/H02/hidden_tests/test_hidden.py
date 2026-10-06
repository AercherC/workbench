from locale2.api import select_language


def test_zero_invalid_wildcard_and_stable_order():
    supported = ["de-DE", "en-US"]
    assert select_language("en;q=0, *;q=0.5", supported) == "de-DE"
    assert select_language("fr;q=oops, en;q=0.7", supported) == "en-US"
    assert select_language("en;q=0.8, de;q=0.8", supported) == "en-US"
    assert select_language("*", []) is None
