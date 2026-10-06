from catalog.service import load_catalog


def test_true_text_remains_enabled() -> None:
    assert load_catalog({"enabled": "true"}) == {"enabled": True}
