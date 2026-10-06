"""事件 JSON 映射。"""

from events.model import Event


def to_dict(event: Event) -> dict[str, str]:
    return {"name": event.name, "payload": event.payload, "source": event.source}


def from_dict(raw: dict[str, str]) -> Event:
    return Event(
        name=raw["name"],
        payload=raw["payload"],
        source=raw.get("source", "unknown"),
    )
