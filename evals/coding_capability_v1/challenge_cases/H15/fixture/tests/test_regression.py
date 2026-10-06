from jsonpatch15.api import patch


def test_empty_patch_returns_equal_new_document():
    source = {"nested": []}
    result = patch(source, [])
    assert result == source and result is not source and result["nested"] is not source["nested"]
