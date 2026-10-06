from dataclasses import dataclass


@dataclass(frozen=True)
class Stock:
    available: int
    reserved: int = 0
