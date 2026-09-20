"""Domain model for telemetry events."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Event:
    """Normalized event data returned by the model layer."""

    name: str
    occurred_at: datetime

    @classmethod
    def from_payload(cls, payload: dict[str, object]) -> "Event":
        """Build an Event from an external mapping."""

        # 种子转换器只接受旧的空格格式，故意无法处理 ISO-8601 输入。
        occurred_at = datetime.strptime(str(payload["occurred_at"]), "%Y-%m-%d %H:%M:%S")
        return cls(str(payload["name"]), occurred_at)
