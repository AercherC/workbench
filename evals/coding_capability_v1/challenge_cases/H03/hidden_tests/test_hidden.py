import pytest
from urls3.canonical import canonical_url


def test_duplicate_query_empty_values_defaults_and_validation():
    assert canonical_url("https://EXAMPLE.com:443?b=&a=2&a=1") == "https://example.com/?a=1&a=2&b="
    assert canonical_url("http://example.com") == "http://example.com/"
    assert canonical_url("http://example.com:8080/x") == "http://example.com:8080/x"
    for raw in ("ftp://example.com/x", "/relative"):
        with pytest.raises(ValueError):
            canonical_url(raw)
