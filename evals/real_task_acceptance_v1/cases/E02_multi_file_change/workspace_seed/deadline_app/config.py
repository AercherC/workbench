"""Application configuration model seeded without timeout support."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AppConfig:
    retries: int = 2
