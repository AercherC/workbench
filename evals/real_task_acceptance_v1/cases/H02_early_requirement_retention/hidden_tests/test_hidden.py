import importlib.util
import os
import unittest
from pathlib import Path


class HiddenRequirementTests(unittest.TestCase):
    """检查完整 requirement 集合，而不把各条约束暴露给 Agent。"""

    # 功能：逐项运行 H02 的 oracle requirement 检查
    # 设计：最终 workspace 直接承载 API、输出和受保护文件的客观状态
    def test_all_requirements(self) -> None:
        workspace = Path(os.environ["KAMA_RTA_WORKSPACE"])
        oracle_path = Path(__file__).parents[1] / "oracle" / "requirements.py"
        spec = importlib.util.spec_from_file_location("h02_requirements", oracle_path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        report = module.evaluate(workspace)
        self.assertTrue(all(report["requirements"].values()), report)


if __name__ == "__main__":
    unittest.main()
