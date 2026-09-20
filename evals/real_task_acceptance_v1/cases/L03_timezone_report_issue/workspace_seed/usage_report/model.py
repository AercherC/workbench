from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .normalize import parse_timestamp


@dataclass(frozen=True)
class UsageEvent:
    user: str
    occurred_at: object
    units: int

    # 从外部 mapping 建立 usage event，种子版本会让坏输入在 ingest 层被跳过。
    @classmethod
    def from_mapping(cls, row: Mapping[str, object]) -> "UsageEvent":
        return cls(
            user=str(row["user"]),
            occurred_at=parse_timestamp(row["occurred_at"]),
            units=int(row["units"]),
        )
