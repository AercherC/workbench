from __future__ import annotations

from pathlib import Path

from .model import AppConfig


class ConfigCache:
    # 初始化按规范化路径和文件修改时间保存的配置缓存。
    def __init__(self) -> None:
        self._entries: dict[Path, tuple[int, AppConfig]] = {}

    # 仅在文件修改时间仍一致时返回缓存配置。
    def get(self, path: Path, modified_ns: int) -> AppConfig | None:
        entry = self._entries.get(path)
        if entry is None or entry[0] != modified_ns:
            return None
        return entry[1]

    # 保存配置及其对应的文件修改时间。
    def put(self, path: Path, modified_ns: int, config: AppConfig) -> None:
        self._entries[path] = (modified_ns, config)
