import pytest
from jsonpatch15.api import patch


def test_remove_replace_atomic_failure_and_invalid_indices():
    source = {"items": ["a", "b"], "keep": {"x": 1}}
    assert patch(
        source,
        [{"op": "remove", "path": "/items/0"}, {"op": "replace", "path": "/keep/x", "value": 2}],
    ) == {"items": ["b"], "keep": {"x": 2}}
    for operations in (
        [{"op": "test", "path": "/keep/x", "value": 2}],
        [{"op": "remove", "path": "/missing"}],
        [{"op": "add", "path": "/items/01", "value": "x"}],
        [{"op": "move", "path": "/keep/x"}],
    ):
        with pytest.raises(ValueError):
            patch(source, operations)
        assert source == {"items": ["a", "b"], "keep": {"x": 1}}
