from __future__ import annotations

from collections.abc import Iterable

from .model import UsageEvent


class EventStore:
    # 保存已经解析的事件，供聚合层重复读取。
    def __init__(self, events: Iterable[UsageEvent]) -> None:
        self._events = tuple(events)

    # 返回不可变事件快照。
    def events(self) -> tuple[UsageEvent, ...]:
        return self._events
