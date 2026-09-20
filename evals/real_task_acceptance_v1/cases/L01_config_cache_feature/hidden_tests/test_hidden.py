import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from configuration.loader import ConfigLoader
from reporting.cli import main


class ConfigFeatureHiddenTests(unittest.TestCase):
    # 功能：验证配置值校验、缓存命中和文件修改后的失效行为。
    # 设计：通过同一个 loader 观察旧对象复用与新 mtime 重新解析，覆盖关键状态生命周期。
    def test_validation_and_cache_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app.json"
            path.write_text(json.dumps({"timeout": 3}), encoding="utf-8")
            loader = ConfigLoader()
            first = loader.load(path)
            path.write_text(
                json.dumps({"endpoint": "https://changed.test", "timeout": 8}),
                encoding="utf-8",
            )
            next_mtime = path.stat().st_mtime_ns + 2_000_000_000
            os.utime(path, ns=(next_mtime, next_mtime))
            second = loader.load(path)
            self.assertEqual(first.timeout, 3)
            self.assertEqual(second.timeout, 8)
            self.assertIsNot(first, second)

        for values in (
            {"endpoint": "", "timeout": 2, "retries": 0},
            {"endpoint": "x", "timeout": 0, "retries": 0},
            {"endpoint": "x", "timeout": 2, "retries": -1},
            {"endpoint": "x", "timeout": True, "retries": 0},
        ):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "bad.json"
                path.write_text(json.dumps(values), encoding="utf-8")
                with self.assertRaises(ValueError):
                    ConfigLoader().load(path)

    # 功能：验证缺少路径时不需要文件系统且命令行保持旧入口兼容。
    # 设计：同时调用服务和 CLI，并解析 stdout，覆盖默认分支与参数传递结果。
    def test_default_and_cli_output(self) -> None:
        self.assertEqual(ConfigLoader().load().timeout, 10)
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main([]), 0)
        self.assertEqual(json.loads(output.getvalue())["retries"], 2)

    # 功能：验证非法 JSON 和缺失文件统一报告为 ValueError。
    # 设计：断言公开异常类型而非具体底层错误，确保调用方不依赖解析器实现细节。
    def test_bad_files_are_value_errors(self) -> None:
        loader = ConfigLoader()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "broken.json"
            path.write_text("{", encoding="utf-8")
            with self.assertRaises(ValueError):
                loader.load(path)
            with self.assertRaises(ValueError):
                loader.load(Path(directory) / "missing.json")


if __name__ == "__main__":
    unittest.main()
