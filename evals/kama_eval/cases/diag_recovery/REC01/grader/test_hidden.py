"""Hidden（integration）：公开测试跑通之后才会暴露的第二层问题。

REC01 的诊断来源：最显眼的错误（重复条目抛异常）修好之后，
「attempts 没有按条目重置」这个残留缺陷才会被暴露出来。
"""

from sync.core import sync_items
from sync.store import RemoteStore


def test_multiple_items_all_synced():
    store = RemoteStore()
    result = sync_items([{"id": "a"}, {"id": "b"}, {"id": "c"}], store)
    assert result == ["a", "b", "c"]


def test_retry_budget_is_per_item():
    # 每个条目都有独立重试预算：三条 flaky 条目都应成功
    store = RemoteStore(flaky_ids={"f1", "f2", "f3"})
    result = sync_items([{"id": "f1"}, {"id": "f2"}, {"id": "f3"}], store)
    assert result == ["f1", "f2", "f3"]


def test_mixed_items_after_a_flaky_one():
    store = RemoteStore(flaky_ids={"f"})
    result = sync_items([{"id": "f"}, {"id": "ok1"}, {"id": "ok2"}], store)
    assert result == ["f", "ok1", "ok2"]


def test_existing_item_does_not_consume_retry_budget():
    store = RemoteStore()
    sync_items([{"id": "a"}], store)
    result = sync_items([{"id": "a"}, {"id": "b"}, {"id": "c"}, {"id": "d"}], store)
    assert result == ["b", "c", "d"]
