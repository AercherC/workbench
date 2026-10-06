from inventory.model import Item


def test_item_value_contract() -> None:
    assert Item("pen", "office", 2, 1.5, True).value == 3.0
