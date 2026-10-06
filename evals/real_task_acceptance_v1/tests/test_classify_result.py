"""验证 outcome、schema、Recovery generation 和完整 summary record 聚合。"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any

try:
    from ..runner.classify_result import (
        classify_record,
        classify_result,
        infer_recovery_coverage,
        summarize_records,
        verifier_status,
    )
    from ..schema import SCHEMA_VERSION
except ImportError:  # unittest -s 直接加载测试文件时使用绝对包路径。
    from evals.real_task_acceptance_v1.runner.classify_result import (
        classify_record,
        classify_result,
        infer_recovery_coverage,
        summarize_records,
        verifier_status,
    )
    from evals.real_task_acceptance_v1.schema import SCHEMA_VERSION


def load_historical_fixture(path: Path) -> dict[str, Any]:
    """显式把旧 fixture 升级到当前 schema，不让 classifier 静默猜版本。"""

    record = json.loads(path.read_text(encoding="utf-8"))
    if "schema_version" not in record:
        record["schema_version"] = SCHEMA_VERSION
    return record


def result_record(
    *,
    outcome: str,
    verifier: str,
    benchmark_valid: bool = True,
) -> dict[str, Any]:
    """构造 summary 测试所需的最小完整 result record。"""

    return {
        "schema_version": SCHEMA_VERSION,
        "benchmark_valid": benchmark_valid,
        "execution": {
            "status": "completed",
            "normal_finish": True,
        },
        "verifier": {
            "status": verifier,
        },
        "final_outcome": outcome,
    }


class ClassifyResultTests(unittest.TestCase):
    """把基础设施事故与 Agent/Runtime 失败保持可审计地区分。"""

    def test_verifier_status_priority(self) -> None:
        """验证 mixed not_run、invalid 和 unknown enum 的派生优先级。"""

        self.assertEqual(verifier_status("pass", "pass", "pass"), "pass")
        self.assertEqual(verifier_status("pass", "fail", "pass"), "fail")
        self.assertEqual(verifier_status("invalid", "pass", "pass"), "invalid")
        self.assertEqual(verifier_status("pass", "not_run", "pass"), "not_run")
        self.assertEqual(verifier_status("not_run", "not_run", "not_run"), "not_run")
        self.assertEqual(verifier_status("unknown", "pass", "pass"), "invalid")

    def test_historical_e02_infra_fixture_is_not_agent_failure(self) -> None:
        """E02 fixture 显式升级后仍必须是 INFRA_ABORT。"""

        fixture = Path(__file__).parent / "fixtures" / "e02_infra_abort" / "result.json"
        record = load_historical_fixture(fixture)
        self.assertEqual(classify_record(record), "INFRA_ABORT")
        summary = summarize_records([record])
        self.assertEqual(summary["functional"]["pass"], 1)
        self.assertEqual(summary["product"]["attempted"], 0)
        self.assertEqual(summary["infrastructure"]["infra_abort"], 1)

    def test_classifier_requires_strict_schema_types(self) -> None:
        """缺失 schema 或字符串 false 不能被 classifier 静默接受。"""

        fixture = Path(__file__).parent / "fixtures" / "e02_infra_abort" / "result.json"
        record = json.loads(fixture.read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            classify_record(record)

        upgraded = load_historical_fixture(fixture)
        upgraded["benchmark_valid"] = "false"
        with self.assertRaises(ValueError):
            classify_record(upgraded)
        upgraded["benchmark_valid"] = True
        upgraded["execution"]["normal_finish"] = "false"
        with self.assertRaises(ValueError):
            classify_record(upgraded)

    def test_invalid_and_not_run_are_harness_invalid(self) -> None:
        """verifier 未完成或自身 invalid 时不归因给 Agent。"""

        for verifier in ("invalid", "not_run"):
            self.assertEqual(
                classify_result(
                    benchmark_valid=True,
                    execution_status="completed",
                    normal_finish=True,
                    verifier_status_value=verifier,
                ),
                "HARNESS_INVALID",
            )

    def test_outcome_priority(self) -> None:
        """验证 PASS、Agent FAIL、Runtime FAIL 和基础设施中断的边界。"""

        self.assertEqual(
            classify_result(
                benchmark_valid=True,
                execution_status="completed",
                normal_finish=True,
                verifier_status_value="pass",
            ),
            "PASS",
        )
        self.assertEqual(
            classify_result(
                benchmark_valid=True,
                execution_status="completed",
                normal_finish=True,
                verifier_status_value="fail",
            ),
            "FAIL_AGENT",
        )
        self.assertEqual(
            classify_result(
                benchmark_valid=True,
                execution_status="runtime_error",
                normal_finish=False,
                verifier_status_value="not_run",
            ),
            "FAIL_RUNTIME",
        )
        self.assertEqual(
            classify_result(
                benchmark_valid=True,
                execution_status="infra_interrupted",
                normal_finish=False,
                verifier_status_value="pass",
            ),
            "INFRA_ABORT",
        )
        self.assertEqual(
            classify_result(
                benchmark_valid=False,
                execution_status="completed",
                normal_finish=True,
                verifier_status_value="pass",
            ),
            "HARNESS_INVALID",
        )

    def test_recovery_requires_a_new_mutation_generation(self) -> None:
        """R1–R5 区分普通修复、二次修改和同 generation 重试。"""

        scenarios = {
            "R1": (
                [
                    {"status": "fail", "returncode": 1, "mutation_generation": 0},
                    {"status": "pass", "returncode": 0, "mutation_generation": 1},
                ],
                "NOT_EXERCISED",
            ),
            "R2": (
                [
                    {"status": "fail", "returncode": 1, "mutation_generation": 0},
                    {"status": "fail", "returncode": 1, "mutation_generation": 1},
                    {"status": "pass", "returncode": 0, "mutation_generation": 2},
                ],
                "EXERCISED",
            ),
            "R3": (
                [
                    {"status": "fail", "returncode": 1, "mutation_generation": 0},
                    {"status": "fail", "returncode": 1, "mutation_generation": 1},
                ],
                "NOT_EXERCISED",
            ),
            "R4": (
                [
                    {"status": "fail", "returncode": 1, "mutation_generation": 0},
                    {"status": "fail", "returncode": 1, "mutation_generation": 1},
                    {"status": "fail", "returncode": 1, "mutation_generation": 1},
                    {"status": "pass", "returncode": 0, "mutation_generation": 1},
                ],
                "NOT_EXERCISED",
            ),
            "R5": (
                [
                    {"status": "fail", "returncode": 1, "mutation_generation": 0},
                    {"status": "fail", "returncode": 1, "mutation_generation": 1},
                    {"status": "fail", "returncode": 1, "mutation_generation": 1},
                    {"status": "pass", "returncode": 0, "mutation_generation": 2},
                ],
                "EXERCISED",
            ),
        }
        for name, (runs, expected) in scenarios.items():
            with self.subTest(name=name):
                self.assertEqual(infer_recovery_coverage(runs), expected)

    def test_summary_uses_complete_records(self) -> None:
        """S1–S5 分离功能正确率、产品可靠性和基础设施比例。"""

        records = [
            result_record(outcome="PASS", verifier="pass"),
            result_record(outcome="FAIL_AGENT", verifier="fail"),
            result_record(outcome="FAIL_RUNTIME", verifier="fail"),
            result_record(outcome="INFRA_ABORT", verifier="pass"),
            result_record(
                outcome="HARNESS_INVALID",
                verifier="invalid",
                benchmark_valid=False,
            ),
        ]
        summary = summarize_records(records)
        self.assertEqual(
            summary["functional"],
            {
                "pass": 2,
                "fail": 2,
                "attempted": 4,
                "pass_rate": 0.5,
            },
        )
        self.assertEqual(
            summary["product"],
            {
                "pass": 1,
                "fail_agent": 1,
                "fail_runtime": 1,
                "attempted": 3,
                "reliability_rate": 1 / 3,
            },
        )
        self.assertEqual(summary["infrastructure"]["infra_abort"], 1)
        self.assertEqual(summary["infrastructure"]["harness_invalid"], 1)
        self.assertEqual(summary["infrastructure"]["infra_abort_rate"], 0.2)
        self.assertEqual(summary["infrastructure"]["harness_invalid_rate"], 0.2)
