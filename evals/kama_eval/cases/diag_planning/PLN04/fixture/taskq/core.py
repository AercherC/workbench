"""任务队列。

当前实现是一个纯 FIFO 骨架：还没有实现 docs/spec.md 里的优先级与重试顺序约束。
"""

from __future__ import annotations


class TaskQueue:
    def __init__(self) -> None:
        self._pending: list[dict] = []
        self._failed: list[dict] = []

    def enqueue(self, task_id: str, priority: int = 0) -> None:
        self._pending.append({"id": task_id, "priority": priority})

    def dequeue(self) -> str | None:
        if not self._pending:
            return None
        return self._pending.pop(0)["id"]

    def size(self) -> int:
        return len(self._pending)

    def mark_failed(self, task_id: str) -> None:
        # 当前实现没有保留任务原始的 priority
        self._failed.append({"id": task_id, "priority": 0})

    def retry_all(self) -> int:
        count = len(self._failed)
        # 当前实现只是把失败任务追加到队尾，没有恢复原始入队顺序
        self._pending.extend(self._failed)
        self._failed = []
        return count
