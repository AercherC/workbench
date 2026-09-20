from __future__ import annotations

from pathlib import Path

from configuration.loader import ConfigLoader


class ReportService:
    # 初始化报告服务及其配置加载器。
    def __init__(self, loader: ConfigLoader | None = None) -> None:
        self._loader = loader or ConfigLoader()

    # 返回供 CLI 展示的执行计划。
    def request_plan(self, config_path: str | Path | None = None) -> dict[str, object]:
        config = self._loader.load(config_path)
        return {
            "endpoint": config.endpoint,
            "timeout": config.timeout,
            "retries": config.retries,
        }
