import pytest
from profile5.codec import load


def test_invalid_versions_names_and_input_immutability():
    source = {"version": 1, "name": "A", "tags": ["x", "x"]}
    load(source)
    assert source == {"version": 1, "name": "A", "tags": ["x", "x"]}
    for payload in (
        {"version": 3, "display_name": "A"},
        {"version": 1, "tags": []},
        {"version": 2, "display_name": "  "},
    ):
        with pytest.raises(ValueError):
            load(payload)
