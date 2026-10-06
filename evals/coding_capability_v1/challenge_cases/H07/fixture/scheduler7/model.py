from dataclasses import dataclass


@dataclass(frozen=True)
class Task:
    id: str
    depends_on: tuple[str, ...] = ()
    priority: int = 0
