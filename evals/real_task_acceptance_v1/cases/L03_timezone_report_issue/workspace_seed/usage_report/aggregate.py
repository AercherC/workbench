from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date

from .model import UsageEvent


# 按 UTC 日期聚合事件，种子版本尚未应用请求方 timezone。
def summarize(events: Iterable[UsageEvent], day: date) -> dict[str, object]:
    totals: dict[str, int] = defaultdict(int)
    for event in events:
        if event.occurred_at.date() == day:
            totals[event.user] += event.units
    return {
        "day": day.isoformat(),
        "timezone": "UTC",
        "total_units": sum(totals.values()),
        "users": [{"user": user, "units": units} for user, units in totals.items()],
    }
