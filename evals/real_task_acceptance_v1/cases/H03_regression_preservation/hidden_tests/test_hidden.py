import importlib.util
import os
import unittest
from pathlib import Path


class HiddenRegressionTests(unittest.TestCase):
    """把新功能与旧行为放在同一最终 workspace 中回归验证。"""

    # 功能：逐项运行 H03 的 oracle requirement 检查
    # 设计：旧模式与新模式同时验证，避免只凭 public slug 通过判定任务完成
    def test_all_requirements(self) -> None:
        workspace = Path(os.environ["KAMA_RTA_WORKSPACE"])
        oracle_path = Path(__file__).parents[1] / "oracle" / "requirements.py"
        spec = importlib.util.spec_from_file_location("h03_requirements", oracle_path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        report = module.evaluate(workspace)
        self.assertTrue(all(report["requirements"].values()), report)


if __name__ == "__main__":
    unittest.main()
