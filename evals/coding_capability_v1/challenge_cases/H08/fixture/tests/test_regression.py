from settings8.service import resolve


def test_zero_layers_remains_empty():
    assert resolve() == {}
