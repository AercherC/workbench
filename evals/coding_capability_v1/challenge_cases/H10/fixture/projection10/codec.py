from .model import Event


def decode(payload: dict) -> Event:
    return Event(**payload)
