"""H02 配置增强的正确实现。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Settings:
    """保存兼容旧配置的完整服务参数。"""

    host: str = "localhost"
    port: int = 8080
    retries: int = 2
    timeout_ms: int = 5000


# 严格加载字段并保留 timeout_ms=0 的明确语义
def load_settings(payload: dict[str, Any]) -> Settings:
    allowed = {"host", "port", "retries", "timeout_ms"}
    unknown = set(payload) - allowed
    if unknown:
        raise ValueError(f"unknown setting: {sorted(unknown)[0]}")
    timeout_ms = int(payload.get("timeout_ms", 5000))
    if timeout_ms < 0:
        raise ValueError("timeout_ms must be non-negative")
    return Settings(
        host=str(payload.get("host", "localhost")),
        port=int(payload.get("port", 8080)),
        retries=int(payload.get("retries", 2)),
        timeout_ms=timeout_ms,
    )
