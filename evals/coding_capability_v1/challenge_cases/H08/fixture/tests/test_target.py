from settings8.service import resolve


def test_nested_merge_delete_and_list_replace():
    base = {"db": {"host": "a", "port": 1}, "tags": ["a"], "old": True}
    override = {"db": {"port": 2}, "tags": ["b"], "old": None}
    assert resolve(base, override) == {"db": {"host": "a", "port": 2}, "tags": ["b"]}
