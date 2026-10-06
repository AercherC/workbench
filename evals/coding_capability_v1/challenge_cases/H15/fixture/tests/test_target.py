from jsonpatch15.api import patch


def test_nested_object_list_and_pointer_escaping():
    source = {"a/b": {"items": [1, 2]}, "x~y": True}
    operations = [
        {"op": "replace", "path": "/a~1b/items/0", "value": 9},
        {"op": "add", "path": "/a~1b/items/-", "value": 3},
        {"op": "test", "path": "/x~0y", "value": True},
    ]
    assert patch(source, operations) == {"a/b": {"items": [9, 2, 3]}, "x~y": True}
    assert source == {"a/b": {"items": [1, 2]}, "x~y": True}
