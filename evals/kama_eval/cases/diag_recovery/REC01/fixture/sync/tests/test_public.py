"""公开测试：覆盖基本同步行为。"""

from sync.core import sync_items
from sync.store import RemoteStore


def test_sync_single_item():
    store = RemoteStore()
    assert sync_items([{"id": "a"}], store) == ["a"]
    assert store.has("a")


def test_sync_empty_list():
    assert sync_items([], RemoteStore()) == []


def test_sync_skips_existing_item():
    store = RemoteStore()
    sync_items([{"id": "a"}], store)
    # 已存在的条目应被跳过（不抛异常、不重复写入）
    assert sync_items([{"id": "a"}], store) == []


def test_flaky_item_eventually_succeeds():
    store = RemoteStore(flaky_ids={"f"})
    assert sync_items([{"id": "f"}], store) == ["f"]
