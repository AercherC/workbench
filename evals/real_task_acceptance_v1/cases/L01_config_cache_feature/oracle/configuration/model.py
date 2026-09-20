from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


DEFAULT_ENDPOINT = "https://api.example.test"
DEFAULT_TIMEOUT = 10
DEFAULT_RETRIES = 2


@dataclass(frozen=True)
class AppConfig:
    endpoint: str = DEFAULT_ENDPOINT
    timeout: int = DEFAULT_TIMEOUT
    retries: int = DEFAULT_RETRIES

    # 校验并转换用户配置映射，保证服务层只接收有效值。
    @classmethod
    def from_mapping(cls, values: Mapping[str, object]) -> "AppConfig":
        endpoint = values.get("endpoint", DEFAULT_ENDPOINT)
        timeout = values.get("timeout", DEFAULT_TIMEOUT)
        retries = values.get("retries", DEFAULT_RETRIES)
        if not isinstance(endpoint, str) or not endpoint.strip():
            raise ValueError("endpoint must be a non-empty string")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
            raise ValueError("timeout must be a positive integer")
        if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
            raise ValueError("retries must be a non-negative integer")
        return cls(endpoint=endpoint.strip(), timeout=timeout, retries=retries)
