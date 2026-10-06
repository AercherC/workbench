from dataclasses import dataclass


@dataclass(frozen=True)
class Event:
    event_id: str
    account: str
    revision: int
    kind: str
    amount: int
