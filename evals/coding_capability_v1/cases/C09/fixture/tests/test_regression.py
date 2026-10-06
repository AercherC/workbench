from names.api import display_name


def test_display_name_existing_behavior() -> None:
    assert display_name("  ada   lovelace ") == "Ada Lovelace"
