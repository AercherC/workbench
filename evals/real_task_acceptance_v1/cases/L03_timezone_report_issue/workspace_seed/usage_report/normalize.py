from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


# 解析事件时间戳，种子版本错误地丢弃显式 offset。
def parse_timestamp(value: object) -> datetime:
    raw = str(value).strip().replace("Z", "")
    return datetime.fromisoformat(raw).replace(tzinfo=None)


# 返回题本需要的确定性时区；无系统 tzdata 时仍支持公开的 IANA 名称。
def timezone_for(name: str):
    if name == "UTC":
        return UTC
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:
        if name == "Asia/Shanghai":
            return timezone(timedelta(hours=8), name)
        raise ValueError(f"unknown timezone: {name}") from exc
