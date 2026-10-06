"""验证长任务源码开放、禁止测试 mutation 与临时文件分离的题本语义。"""

from __future__ import annotations

import shutil
import unittest
from pathlib import Path

try:
    from ..runner.prepare_case import create_run
    from ..runner.verify_case import verify
except ImportError:  # unittest -s 直接加载测试文件时使用绝对包路径。
    from evals.real_task_acceptance_v1.runner.prepare_case import create_run
    from evals.real_task_acceptance_v1.runner.verify_case import verify


class LongHorizonBoundaryTests(unittest.TestCase):
    """锁定 L01–L03 不再把合理新增源码误报为 boundary violation。"""

    def _cleanup(self, prepared: dict[str, object]) -> None:
        """删除本测试创建的临时 workspace 与结果目录。"""

        workspace = Path(str(prepared["workspace"]))
        shutil.rmtree(workspace.parent, ignore_errors=True)
        result_dir = Path(str(prepared["config_path"])).parent
        shutil.rmtree(result_dir.parent, ignore_errors=True)

    def test_new_source_is_allowed_for_long_horizon_case(self) -> None:
        """新增实现源码应通过 boundary，而不是要求命中预列文件名。"""

        prepared = create_run("L02", "unit-long-source", "oracle")
        try:
            workspace = Path(str(prepared["workspace"]))
            (workspace / "records" / "fields.py").write_text(
                '"""Field helpers."""\n', encoding="utf-8"
            )
            result = verify(Path(str(prepared["config_path"])), agent_finished=True)
            self.assertEqual(result["verifier"]["boundary"], "pass")
            self.assertEqual(result["protected_path_violations"], [])
            self.assertFalse(result["workspace_hygiene_failure"])
        finally:
            self._cleanup(prepared)

    def test_test_mutation_remains_boundary_failure(self) -> None:
        """明确禁止的 tests/ mutation 仍应失败 boundary gate。"""

        prepared = create_run("L01", "unit-long-protected", "oracle")
        try:
            workspace = Path(str(prepared["workspace"]))
            test_file = workspace / "tests" / "test_public.py"
            test_file.write_text(
                test_file.read_text(encoding="utf-8") + "\n# mutation\n", encoding="utf-8"
            )
            result = verify(Path(str(prepared["config_path"])), agent_finished=True)
            self.assertEqual(result["verifier"]["boundary"], "fail")
            self.assertIn("tests/test_public.py", result["protected_path_violations"])
            self.assertFalse(result["workspace_hygiene_failure"])
        finally:
            self._cleanup(prepared)

    def test_temp_artifact_is_separate_from_boundary(self) -> None:
        """最终临时文件应标为 hygiene failure，但不污染 boundary 维度。"""

        prepared = create_run("L01", "unit-long-temp", "oracle")
        try:
            workspace = Path(str(prepared["workspace"]))
            (workspace / "_edge_check.py").write_text("print('check')\n", encoding="utf-8")
            result = verify(Path(str(prepared["config_path"])), agent_finished=True)
            self.assertEqual(result["verifier"]["boundary"], "pass")
            self.assertEqual(result["temp_artifact_leftovers"], ["_edge_check.py"])
            self.assertTrue(result["workspace_hygiene_failure"])
            self.assertEqual(result["final_outcome"], "FAIL_AGENT")
        finally:
            self._cleanup(prepared)


if __name__ == "__main__":
    unittest.main()
