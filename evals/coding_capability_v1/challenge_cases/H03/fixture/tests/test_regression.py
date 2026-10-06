from urls3.legacy import canonical_url


def test_legacy_normalizer_is_unchanged():
    assert canonical_url("HTTP://A/") == "HTTP://A"
