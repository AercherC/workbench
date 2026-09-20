"""Parser layer for telemetry payloads."""

from .model import Event


def parse_event(payload: dict[str, object]) -> Event:
    """Delegate payload conversion to the domain model."""

    return Event.from_payload(payload)
