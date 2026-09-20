"""Oracle domain model for the cross-module diagnosis case."""

from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(frozen=True)
class Event:
    """Normalized event data returned by the model layer."""

    name: str
    occurred_at: datetime

    @classmethod
    def from_payload(cls, payload: dict[str, object]) -> "Event":
        """Parse and validate the external event representation."""

        name = str(payload["name"]).strip()
        if not name:
            raise ValueError("event name must not be empty")
        raw_timestamp = str(payload["occurred_at"]).strip()
        if raw_timestamp.endswith("Z"):
            raw_timestamp = raw_timestamp[:-1] + "+00:00"
        occurred_at = datetime.fromisoformat(raw_timestamp)
        if occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=UTC)
        return cls(name, occurred_at)
