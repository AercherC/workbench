from __future__ import annotations

from collections.abc import Iterable, Mapping

from .model import UsageEvent


# 将所有外部 rows 严格转换为事件，首个坏输入立即暴露给 API 调用方。
def read_events(rows: Iterable[Mapping[str, object]]) -> list[UsageEvent]:
    return [UsageEvent.from_mapping(row) for row in rows]
