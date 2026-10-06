"""H02 配置输出的正确实现。"""

from __future__ import annotations

from .config import Settings


# 在既有字段顺序末尾追加 timeout_ms，保持旧输出前缀稳定
def format_settings(settings: Settings) -> str:
    return (
        f"host={settings.host} port={settings.port} retries={settings.retries} "
        f"timeout_ms={settings.timeout_ms}"
    )
