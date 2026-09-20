"""Oracle configuration model with timeout support."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AppConfig:
    retries: int = 2
    timeout: float = 30.0
