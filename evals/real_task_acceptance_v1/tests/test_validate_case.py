"""验证 canonical public command、Oracle 和 NOP validity gate。"""

from __future__ import annotations

import shutil
import unittest
from pathlib import Path

try:
    from ..runner.common import RESULTS_ROOT
    from ..runner.prepare_case import create_run
    from ..runner.validate_case import validate_manifest
    from ..runner.verify_case import run_public_test
except ImportError:  # unittest -s 直接加载测试文件时使用绝对包路径。
    from evals.real_task_acceptance_v1.runner.common import RESULTS_ROOT
    from evals.real_task_acceptance_v1.runner.prepare_case import create_run
    from evals.real_task_acceptance_v1.runner.validate_case import validate_manifest
    from evals.real_task_acceptance_v1.runner.verify_case import run_public_test


class ValidateCaseTests(unittest.TestCase):
    """确保题本健康检查不会把 import/collection error 当作 NOP 失败。"""

    def test_manifest_structure_is_valid(self) -> None:
        """所有 case 都应声明 repo-root 和同一条 canonical command。"""

        report = validate_manifest()
        self.assertTrue(report["valid"], report)

    def test_public_command_has_valid_oracle_and_business_nop_failure(self) -> None:
        """E01 的 Oracle 应通过，NOP 应执行测试后以业务失败退出。"""

        prepared_oracle = create_run("E01", "unit-validate-oracle", "oracle")
        prepared_nop = create_run("E01", "unit-validate-nop", "nop")
        try:
            oracle_case = {
                "public_test_command": [
                    "python",
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    "tests",
                    "-p",
                    "test_public.py",
                ],
                "timeout_seconds": 15,
            }
            oracle_result = run_public_test(oracle_case, Path(str(prepared_oracle["workspace"])))
            nop_result = run_public_test(oracle_case, Path(str(prepared_nop["workspace"])))
            self.assertEqual(oracle_result["status"], "pass")
            self.assertGreater(oracle_result["tests_run"], 0)
            self.assertEqual(nop_result["status"], "fail")
            self.assertEqual(nop_result["failure_reason"], "test_failure")
            self.assertGreater(nop_result["tests_run"], 0)
        finally:
            shutil.rmtree(Path(str(prepared_oracle["workspace"])).parent)
            shutil.rmtree(Path(str(prepared_nop["workspace"])).parent)
            shutil.rmtree(RESULTS_ROOT / "unit-validate-oracle")
            shutil.rmtree(RESULTS_ROOT / "unit-validate-nop")
