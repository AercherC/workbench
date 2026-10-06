from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    display_name: str
    tags: tuple[str, ...]
    active: bool = True
