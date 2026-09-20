from __future__ import annotations

from collections.abc import Iterable, Mapping

from .model import UsageEvent


# 将外部 rows 转成事件，种子版本会静默丢弃坏输入。
def read_events(rows: Iterable[Mapping[str, object]]) -> list[UsageEvent]:
    events: list[UsageEvent] = []
    for row in rows:
        try:
            events.append(UsageEvent.from_mapping(row))
        except (KeyError, TypeError, ValueError):
            continue
    return events
