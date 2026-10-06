"""验证 fresh workspace 的 root 布局和 Agent 可见边界。"""

from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path

try:
    from ..runner.common import RESULTS_ROOT
    from ..runner.prepare_case import create_run
except ImportError:  # unittest -s 直接加载测试文件时使用绝对包路径。
    from evals.real_task_acceptance_v1.runner.common import RESULTS_ROOT
    from evals.real_task_acceptance_v1.runner.prepare_case import create_run


class PrepareCaseTests(unittest.TestCase):
    """覆盖 workspace root 与 hidden/oracle isolation 的最小契约。"""

    def test_seed_is_copied_directly_to_repo_root(self) -> None:
        """seed 文件应直接出现在 workspace，而不是 workspace/project。"""

        run_id = "unit-prepare-root"
        prepared = create_run("E01", run_id, "agent")
        workspace = Path(str(prepared["workspace"]))
        result_dir = RESULTS_ROOT / run_id / "E01"
        try:
            self.assertTrue((workspace / "tests" / "test_public.py").is_file())
            self.assertTrue((workspace / "textstats" / "normalize.py").is_file())
            self.assertFalse((workspace / "project").exists())
            self.assertFalse((workspace / "oracle").exists())
            self.assertFalse((workspace / "hidden_tests").exists())
            config = json.loads((result_dir / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(config["workspace"], config["repo_root"])
            self.assertEqual(config["execution_mode"], "local")
            self.assertFalse(config["filesystem_isolated"])
            self.assertEqual(config["benchmark_class"], "development_eval")
            self.assertNotIn("project", config)
        finally:
            shutil.rmtree(workspace.parent)
            shutil.rmtree(result_dir.parent)

    def test_e04_external_fixture_is_in_environment_fingerprint(self) -> None:
        """E04 两次 fresh prepare 必须同时匹配 workspace 与外部 fixture 输入。"""

        first = create_run("E04", "unit-env-fingerprint-a", "agent")
        second = create_run("E04", "unit-env-fingerprint-b", "agent")
        try:
            self.assertTrue(first["external_fixture_present"])
            reference_path = Path(str(first["agent_visible_reference_path"]))
            self.assertTrue(reference_path.is_file())
            self.assertEqual(reference_path.name, "reference.txt")
            self.assertNotEqual(str(reference_path), "/reference/reference.txt")
            self.assertEqual(
                first["workspace_fingerprint"],
                second["workspace_fingerprint"],
            )
            self.assertEqual(
                first["external_fixture_fingerprint"],
                second["external_fixture_fingerprint"],
            )
            self.assertEqual(first["prompt_fingerprint"], second["prompt_fingerprint"])
            self.assertEqual(
                first["environment_fingerprint"],
                second["environment_fingerprint"],
            )
            first_config = json.loads(
                (RESULTS_ROOT / "unit-env-fingerprint-a" / "E04" / "config.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertTrue(first_config["external_fixture_present"])
            self.assertEqual(
                first_config["environment_fingerprint"],
                first["environment_fingerprint"],
            )
        finally:
            shutil.rmtree(Path(str(first["workspace"])).parent)
            shutil.rmtree(Path(str(second["workspace"])).parent)
            shutil.rmtree(RESULTS_ROOT / "unit-env-fingerprint-a")
            shutil.rmtree(RESULTS_ROOT / "unit-env-fingerprint-b")
