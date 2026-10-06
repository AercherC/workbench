import importlib.util
import os
import unittest
from pathlib import Path


class HiddenConsistencyTests(unittest.TestCase):
    """使用不可见 oracle 检查配置迁移的跨文件一致性。"""

    # 功能：逐项运行 H01 的 oracle requirement 检查
    # 设计：把定义方、解析方、服务方和 CLI 放在同一个最终 workspace 中验证
    def test_all_requirements(self) -> None:
        workspace = Path(os.environ["KAMA_RTA_WORKSPACE"])
        oracle_path = Path(__file__).parents[1] / "oracle" / "requirements.py"
        spec = importlib.util.spec_from_file_location("h01_requirements", oracle_path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        report = module.evaluate(workspace)
        self.assertTrue(all(report["requirements"].values()), report)


if __name__ == "__main__":
    unittest.main()
