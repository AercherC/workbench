"""配置文本输出适配层。"""

from __future__ import annotations

from .config import Settings


# 保持已有的稳定单行配置输出格式
def format_settings(settings: Settings) -> str:
    return f"host={settings.host} port={settings.port} retries={settings.retries}"
