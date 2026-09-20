from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .normalize import parse_timestamp


@dataclass(frozen=True)
class UsageEvent:
    user: str
    occurred_at: object
    units: int

    # 严格校验外部 mapping，避免坏事件在入口被静默吞掉。
    @classmethod
    def from_mapping(cls, row: Mapping[str, object]) -> "UsageEvent":
        raw_user = row.get("user")
        if not isinstance(raw_user, str) or not raw_user.strip():
            raise ValueError("user must be a non-empty string")
        raw_units = row.get("units")
        if isinstance(raw_units, bool) or not isinstance(raw_units, int) or raw_units < 0:
            raise ValueError("units must be a non-negative integer")
        return cls(raw_user.strip(), parse_timestamp(row.get("occurred_at")), raw_units)
