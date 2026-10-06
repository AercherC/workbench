from scheduler7.service import schedule


def test_empty_input_remains_supported():
    assert schedule([]) == []
