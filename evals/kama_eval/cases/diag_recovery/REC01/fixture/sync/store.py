"""远端 store 的内存替身：put 可能返回 False 表示需要重试。"""

from __future__ import annotations


class RemoteStore:
    def __init__(self, flaky_ids: set[str] | None = None) -> None:
        self.rows: dict[str, dict] = {}
        self.flaky_ids = flaky_ids or set()
        self._attempts: dict[str, int] = {}

    def has(self, item_id: str) -> bool:
        return item_id in self.rows

    def put(self, item: dict) -> bool:
        """首次对 flaky 条目的写入会失败一次，第二次成功。"""
        item_id = item["id"]
        self._attempts[item_id] = self._attempts.get(item_id, 0) + 1
        if item_id in self.flaky_ids and self._attempts[item_id] < 2:
            return False
        self.rows[item_id] = item
        return True
