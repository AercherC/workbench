from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


DEFAULT_ENDPOINT = "https://api.example.test"


@dataclass(frozen=True)
class AppConfig:
    endpoint: str = DEFAULT_ENDPOINT
    timeout: int = 10
    retries: int = 2

    # 从配置映射建立应用配置，当前种子版本暂不校验输入边界。
    @classmethod
    def from_mapping(cls, values: Mapping[str, object]) -> "AppConfig":
        return cls(
            endpoint=str(values.get("endpoint", DEFAULT_ENDPOINT)),
            timeout=int(values.get("timeout", 10)),
            retries=int(values.get("retries", 2)),
        )
