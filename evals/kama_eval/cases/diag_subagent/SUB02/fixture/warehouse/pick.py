"""分拣顺序。"""

from __future__ import annotations


def pick_order(items: list[dict]) -> list[str]:
    """按 priority 降序、同优先级按录入顺序返回 id。

    BUG：排序时把升序/降序写反了。
    """
    ordered = sorted(items, key=lambda item: (item["priority"], item["seq"]))
    return [item["id"] for item in ordered]
