from __future__ import annotations

from pathlib import Path

from .model import AppConfig


class ConfigCache:
    # 初始化按路径保存的配置缓存。
    def __init__(self) -> None:
        self._entries: dict[Path, AppConfig] = {}

    # 读取路径缓存，种子版本不检查文件变化。
    def get(self, path: Path) -> AppConfig | None:
        return self._entries.get(path)

    # 保存一份路径配置。
    def put(self, path: Path, config: AppConfig) -> None:
        self._entries[path] = config
