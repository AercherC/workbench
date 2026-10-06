from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    """保存运行配置的三个业务字段。"""

    timeout: int = 30
    retries: int = 0
    endpoint: str = "https://example.test"
