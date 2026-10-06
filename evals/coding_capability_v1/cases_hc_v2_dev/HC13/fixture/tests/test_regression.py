from projection10.service import project


def test_empty_projection_remains_empty():
    assert project([]) == {}
