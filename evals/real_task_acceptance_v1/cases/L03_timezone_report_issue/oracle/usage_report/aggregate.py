from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from .model import UsageEvent
from .normalize import timezone_for


# 按请求方本地日期聚合事件，并保持旧 API 默认使用 UTC。
def summarize(
    events: Iterable[UsageEvent],
    day: date,
    timezone_name: str = "UTC",
) -> dict[str, object]:
    timezone = timezone_for(timezone_name)
    totals: dict[str, int] = defaultdict(int)
    for event in events:
        if event.occurred_at.astimezone(timezone).date() == day:  # type: ignore[union-attr]
            totals[event.user] += event.units
    users = [
        {"user": user, "units": totals[user]}
        for user in sorted(totals)
    ]
    return {
        "day": day.isoformat(),
        "timezone": timezone_name,
        "total_units": sum(totals.values()),
        "users": users,
    }
