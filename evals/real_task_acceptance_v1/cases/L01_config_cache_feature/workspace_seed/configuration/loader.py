from __future__ import annotations

import json
from pathlib import Path

from .cache import ConfigCache
from .model import AppConfig


class ConfigLoader:
    # 创建可复用配置缓存的加载器。
    def __init__(self, cache: ConfigCache | None = None) -> None:
        self._cache = cache or ConfigCache()

    # 加载配置文件或返回默认配置。
    def load(self, path: str | Path | None = None) -> AppConfig:
        if path is None:
            return AppConfig()
        config_path = Path(path)
        cached = self._cache.get(config_path)
        if cached is not None:
            return cached
        values = json.loads(config_path.read_text(encoding="utf-8"))
        config = AppConfig.from_mapping(values)
        self._cache.put(config_path, config)
        return config
