from __future__ import annotations

from datetime import datetime


# 解析事件时间戳，种子版本错误地丢弃显式 offset。
def parse_timestamp(value: object) -> datetime:
    raw = str(value).strip().replace("Z", "")
    return datetime.fromisoformat(raw).replace(tzinfo=None)
