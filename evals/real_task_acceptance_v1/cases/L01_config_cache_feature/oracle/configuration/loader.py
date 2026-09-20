from __future__ import annotations

import json
from pathlib import Path

from .cache import ConfigCache
from .model import AppConfig


class ConfigLoader:
    # 创建可复用配置缓存的加载器。
    def __init__(self, cache: ConfigCache | None = None) -> None:
        self._cache = cache or ConfigCache()

    # 加载配置文件或返回默认配置，并在文件变化后失效缓存。
    def load(self, path: str | Path | None = None) -> AppConfig:
        if path is None:
            return AppConfig()
        config_path = Path(path).expanduser().resolve()
        try:
            modified_ns = config_path.stat().st_mtime_ns
        except OSError as exc:
            raise ValueError(f"config file is not readable: {config_path}") from exc
        cached = self._cache.get(config_path, modified_ns)
        if cached is not None:
            return cached
        try:
            values = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"invalid config file: {config_path}") from exc
        if not isinstance(values, dict):
            raise ValueError("config root must be a JSON object")
        config = AppConfig.from_mapping(values)
        self._cache.put(config_path, modified_ns, config)
        return config
