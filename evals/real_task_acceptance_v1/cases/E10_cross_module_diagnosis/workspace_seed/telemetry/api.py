"""Public API for telemetry events."""

from .parser import parse_event


def handle_event(payload: dict[str, object]) -> dict[str, str]:
    """Convert one external payload into the public response shape."""

    event = parse_event(payload)
    return {"name": event.name, "occurred_at": event.occurred_at.isoformat()}
