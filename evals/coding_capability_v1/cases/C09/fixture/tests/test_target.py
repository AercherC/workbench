from names.api import normalize_many


def test_many_names_share_display_normalization() -> None:
    assert normalize_many(["  ada   lovelace ", "GRACE hopper"]) == [
        "Ada Lovelace",
        "Grace Hopper",
    ]
