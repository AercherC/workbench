from dataclasses import dataclass


@dataclass(frozen=True)
class Route:
    method: str
    pattern: str
    handler: str
