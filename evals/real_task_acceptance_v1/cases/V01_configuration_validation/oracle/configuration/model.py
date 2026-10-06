from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    """保存校验后的运行配置。"""

    timeout: int = 30
    retries: int = 0
    endpoint: str = "https://example.test"
