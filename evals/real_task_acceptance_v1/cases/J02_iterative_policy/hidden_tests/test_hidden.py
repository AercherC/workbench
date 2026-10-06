import importlib.util
import os
import unittest
from pathlib import Path


class HiddenBackoffTests(unittest.TestCase):
    """验证组合解析、完整匹配和范围规则。"""

    def test_requirements(self) -> None:
        workspace = Path(os.environ["KAMA_RTA_WORKSPACE"])
        oracle_path = Path(__file__).parents[1] / "oracle" / "requirements.py"
        spec = importlib.util.spec_from_file_location("j02_requirements", oracle_path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        report = module.evaluate(workspace)
        self.assertTrue(all(report["requirements"].values()), report)


if __name__ == "__main__":
    unittest.main()
