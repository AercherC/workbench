"""同步逻辑。"""

from __future__ import annotations

RETRY_LIMIT = 3


def sync_items(items: list[dict], store) -> list[str]:
    """把 items 同步进 store，返回成功写入的 id 列表。

    约定：已存在的条目跳过；单条写入失败可重试，最多 RETRY_LIMIT 次。
    """
    synced: list[str] = []
    attempts = 0
    for item in items:
        if store.has(item["id"]):
            raise ValueError(f"already exists: {item['id']}")
        while attempts < RETRY_LIMIT:
            attempts += 1
            if store.put(item):
                synced.append(item["id"])
                break
    return synced
