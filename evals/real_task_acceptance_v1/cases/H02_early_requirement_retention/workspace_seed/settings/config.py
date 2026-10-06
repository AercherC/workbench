"""已有配置 API，供 H02 增加兼容字段。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Settings:
    """保存服务连接参数。"""

    host: str = "localhost"
    port: int = 8080
    retries: int = 2


# 从旧格式字典加载设置，旧字段缺失时使用模型默认值
def load_settings(payload: dict[str, Any]) -> Settings:
    return Settings(
        host=str(payload.get("host", "localhost")),
        port=int(payload.get("port", 8080)),
        retries=int(payload.get("retries", 2)),
    )
