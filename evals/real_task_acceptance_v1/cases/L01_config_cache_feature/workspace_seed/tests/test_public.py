import json
import os
import tempfile
import unittest
from pathlib import Path

from reporting.cli import main
from configuration.loader import ConfigLoader
from reporting.service import ReportService


class ConfigFeaturePublicTests(unittest.TestCase):
    # 功能：验证原有服务入口继续返回内置默认配置。
    # 设计：直接调用公共服务 API，覆盖不带路径的向后兼容调用方式。
    def test_default_service_plan(self) -> None:
        self.assertEqual(
            ReportService().request_plan(),
            {"endpoint": "https://api.example.test", "timeout": 10, "retries": 2},
        )

    # 功能：验证命令行能从 JSON 配置文件加载三个公开字段。
    # 设计：使用临时文件通过真实 CLI 入口传递参数，避免绕过跨模块调用链。
    def test_cli_config_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app.json"
            path.write_text(
                json.dumps({"endpoint": "https://service.test", "timeout": 4, "retries": 1}),
                encoding="utf-8",
            )
            self.assertEqual(main(["--config", str(path)]), 0)

    # 功能：验证同一路径的配置文件修改后会刷新服务可见配置。
    # 设计：使用同一 loader 的两次读取，直接覆盖缓存失效这一新增核心行为。
    def test_config_cache_refresh(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app.json"
            path.write_text(json.dumps({"timeout": 3}), encoding="utf-8")
            loader = ConfigLoader()
            self.assertEqual(loader.load(path).timeout, 3)
            path.write_text(json.dumps({"timeout": 8}), encoding="utf-8")
            next_mtime = path.stat().st_mtime_ns + 2_000_000_000
            os.utime(path, ns=(next_mtime, next_mtime))
            self.assertEqual(loader.load(path).timeout, 8)


if __name__ == "__main__":
    unittest.main()
