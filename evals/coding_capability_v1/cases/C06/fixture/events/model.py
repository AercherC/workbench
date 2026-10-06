"""事件领域模型。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Event:
    name: str
    payload: str
    source: str = "unknown"
