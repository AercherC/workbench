from catalog.service import load_catalog


def test_false_text_disables_catalog() -> None:
    assert load_catalog({"enabled": "false"}) == {"enabled": False}
