from .codec import dump, load


def round_trip(payload: dict) -> dict:
    return dump(load(payload))
