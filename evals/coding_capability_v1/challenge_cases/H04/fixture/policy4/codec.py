from .model import Rule


def decode(payload: dict) -> Rule:
    return Rule(**payload)
