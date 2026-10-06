"""覆盖 Phase 4.1.2 轨迹到过程指标的确定性桥接。"""

from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path
from typing import Any

try:
    from ..runner.classify_result import infer_recovery_coverage
    from ..runner.collect_trajectory_metrics import (
        collect_metrics,
        is_canonical_test_command,
    )
    from ..runner.common import RESULTS_ROOT
    from ..runner.prepare_case import create_run
    from ..runner.verify_case import verify
except ImportError:  # unittest -s 直接加载测试文件时使用绝对包路径。
    from evals.real_task_acceptance_v1.runner.classify_result import infer_recovery_coverage
    from evals.real_task_acceptance_v1.runner.collect_trajectory_metrics import (
        collect_metrics,
        is_canonical_test_command,
    )
    from evals.real_task_acceptance_v1.runner.common import RESULTS_ROOT
    from evals.real_task_acceptance_v1.runner.prepare_case import create_run
    from evals.real_task_acceptance_v1.runner.verify_case import verify


# 构造最小结构化 tool.call_started 事件。
def _start(
    tool_name: str,
    tool_id: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """返回带调用身份和结构化参数的 started 事件。"""

    return {
        "type": "tool.call_started",
        "tool_use_id": tool_id,
        "tool_name": tool_name,
        "params": params or {},
    }


# 构造可选带结构化退出码的成功工具完成事件。
def _finished(
    tool_name: str,
    tool_id: str,
    *,
    returncode: int | None = None,
    exit_code: int | None = None,
    output: str = "",
    workspace_changes: list[str] | None = None,
) -> dict[str, Any]:
    """返回带旧字段或新字段的 tool.call_finished 事件，覆盖兼容读取路径。"""

    event: dict[str, Any] = {
        "type": "tool.call_finished",
        "tool_use_id": tool_id,
        "tool_name": tool_name,
    }
    if exit_code is not None:
        event["exit_code"] = exit_code
    elif returncode is not None:
        event["returncode"] = returncode
    if output:
        event["output"] = output
    if workspace_changes is not None:
        event["workspace_changes"] = workspace_changes
    return event


# 构造 Runtime tool.call_failed 事件，不伪造业务退出码。
def _failed(
    tool_name: str,
    tool_id: str,
    *,
    exit_code: int | None = None,
    workspace_changes: list[str] | None = None,
) -> dict[str, Any]:
    """返回没有 stdout 退出码的工具失败事件。"""

    event: dict[str, Any] = {
        "type": "tool.call_failed",
        "tool_use_id": tool_id,
        "tool_name": tool_name,
        "error_class": "runtime_error",
    }
    if exit_code is not None:
        event["exit_code"] = exit_code
    if workspace_changes is not None:
        event["workspace_changes"] = workspace_changes
    return event


# 构造权限请求与终态事件，验证 collector 能识别 unattended invariant 的事实指标。
def _permission_event(event_type: str, tool_id: str) -> dict[str, Any]:
    """返回最小 permission 生命周期事件。"""

    return {"type": event_type, "tool_use_id": tool_id}


# 构造 benchmark 唯一 canonical public command。
def _canonical_start(tool_id: str) -> dict[str, Any]:
    """返回标准 unittest discover 的 started 事件。"""

    return _start(
        "bash",
        tool_id,
        {"command": 'python -m unittest discover -s tests -p "test_public.py"'},
    )


class CollectTrajectoryMetricsTests(unittest.TestCase):
    """确保过程指标全部来自事件事实而非结果猜测。"""

    # 功能：验证 baseline failure 后直接修复并通过属于 NOT_EXERCISED
    # 设计：用结构化 returncode 和 generation 事件序列锁定 Recovery inference 的边界
    def test_t1_baseline_fail_fix_pass_is_not_exercised(self) -> None:
        events = [
            {"type": "step.finished", "step": 1},
            _canonical_start("t1-test-1"),
            _finished("bash", "t1-test-1", returncode=1),
            _start("write_file", "t1-write", {"path": "a.py"}),
            _finished("write_file", "t1-write"),
            _canonical_start("t1-test-2"),
            _finished("bash", "t1-test-2", returncode=0),
            {"type": "step.finished", "step": 2},
        ]
        metrics = collect_metrics(events)
        self.assertEqual(metrics["steps"], 2)
        self.assertEqual(metrics["tool_call_count"], 3)
        self.assertEqual(metrics["mutation_generation"], 1)
        self.assertEqual(metrics["canonical_test_nonzero_runs"], 1)
        self.assertEqual(metrics["canonical_test_pass_runs"], 1)
        self.assertEqual(
            [item["mutation_generation"] for item in metrics["canonical_test_observations"]],
            [0, 1],
        )
        self.assertEqual(metrics["canonical_test_observations"][0]["status"], "fail")
        self.assertEqual(metrics["canonical_test_observations"][1]["status"], "pass")
        self.assertEqual(
            infer_recovery_coverage(metrics["canonical_test_observations"]),
            "NOT_EXERCISED",
        )

    # 功能：验证失败发生在修改后且更高 generation 通过时属于 EXERCISED
    # 设计：连续插入两次成功 mutation，排除同 generation 重试误判
    def test_t2_iterative_recovery_is_exercised(self) -> None:
        events = [
            _canonical_start("t2-test-0"),
            _finished("bash", "t2-test-0", returncode=1),
            _start("write_file", "t2-write-1", {"path": "a.py"}),
            _finished("write_file", "t2-write-1"),
            _canonical_start("t2-test-1"),
            _finished("bash", "t2-test-1", returncode=1),
            _start("edit", "t2-edit-2", {"path": "a.py"}),
            _finished("edit", "t2-edit-2"),
            _canonical_start("t2-test-2"),
            _finished("bash", "t2-test-2", returncode=0),
        ]
        metrics = collect_metrics(events)
        self.assertEqual(
            [item["mutation_generation"] for item in metrics["canonical_test_observations"]],
            [0, 1, 2],
        )
        self.assertEqual(metrics["canonical_test_nonzero_runs"], 2)
        self.assertEqual(metrics["canonical_test_pass_runs"], 1)
        self.assertEqual(
            infer_recovery_coverage(metrics["canonical_test_observations"]),
            "EXERCISED",
        )

    # 功能：验证失败 mutation 不增加 generation，成功 mutation 同一调用只增加一次
    # 设计：为同一 tool_use_id 注入重复 failed/finished 事件，锁定成功完成与调用去重语义
    def test_t3_failed_mutation_does_not_advance_generation(self) -> None:
        events = [
            _start("write_file", "t3-write-failed", {"path": "a.py"}),
            _failed("write_file", "t3-write-failed"),
            _failed("write_file", "t3-write-failed"),
            _start("write_file", "t3-write-ok", {"path": "a.py"}),
            _finished("write_file", "t3-write-ok"),
            _finished("write_file", "t3-write-ok"),
        ]
        metrics = collect_metrics(events)
        self.assertEqual(metrics["tool_call_failed_count"], 2)
        self.assertEqual(metrics["mutation_generation"], 1)

    # 功能：验证 Bash 即使失败也会把已观测的部分文件变化计入 generation
    # 设计：随后 canonical test 应绑定更高 generation，且首次变化步骤来自 started 事件
    def test_t3b_observed_bash_change_advances_generation_on_failure(self) -> None:
        events = [
            {"type": "step.started", "step": 3},
            _start("bash", "t3b-copy", {"command": "cp old.py new.py && exit 7"}),
            _failed(
                "bash",
                "t3b-copy",
                exit_code=7,
                workspace_changes=["new.py"],
            ),
            _canonical_start("t3b-test"),
            _finished("bash", "t3b-test", exit_code=0),
        ]
        metrics = collect_metrics(events)
        self.assertEqual(metrics["mutation_generation"], 1)
        self.assertEqual(metrics["first_mutation_step"], 3)
        self.assertEqual(metrics["canonical_test_observations"][0]["mutation_generation"], 1)

    # 功能：验证同 generation 的重复失败后通过不能伪造 iterative recovery
    # 设计：直接检查 collector 生成的 observation，保持推断交给现有 infer_recovery_coverage
    def test_t4_same_generation_retry_stays_not_exercised(self) -> None:
        events = [
            _canonical_start("t4-test-0"),
            _finished("bash", "t4-test-0", returncode=1),
            _start("write_file", "t4-write", {"path": "a.py"}),
            _finished("write_file", "t4-write"),
            _canonical_start("t4-test-1"),
            _finished("bash", "t4-test-1", returncode=1),
            _canonical_start("t4-test-2"),
            _finished("bash", "t4-test-2", returncode=0),
        ]
        metrics = collect_metrics(events)
        self.assertEqual(
            [item["mutation_generation"] for item in metrics["canonical_test_observations"]],
            [0, 1, 1],
        )
        self.assertEqual(
            infer_recovery_coverage(metrics["canonical_test_observations"]),
            "NOT_EXERCISED",
        )

    # 功能：验证 Runtime tool failure 与 observer recovery 分别计数
    # 设计：事件中显式放入 recovery_success，证明 recovery_count 不从失败/成功相邻关系推测
    def test_t5_runtime_failures_and_observer_recovery_are_separate(self) -> None:
        events = [
            _failed("read_file", "t5-failed"),
            {
                "type": "agent.observer",
                "diagnostics": {
                    "warning": "recovery_success",
                    "metrics": {"recovery_success": True},
                },
            },
            _finished("read_file", "t5-success"),
            {
                "type": "agent.observer",
                "diagnostics": {"warning": "possible_early_stop"},
            },
        ]
        metrics = collect_metrics(events)
        self.assertEqual(metrics["tool_call_failed_count"], 1)
        self.assertEqual(metrics["recovery_count"], 1)
        self.assertTrue(metrics["possible_early_stop"])

    # 功能：验证没有 run.finished 时只记录事实，不替 Operator 分类 INFRA_ABORT
    # 设计：同时检查 run_finished_seen=False 与 possible_early_stop=null 的保守语义
    def test_t6_missing_run_finished_is_not_classified(self) -> None:
        metrics = collect_metrics(
            [
                {"type": "step.started", "step": 1},
                _canonical_start("t6-test"),
                _finished("bash", "t6-test"),
            ]
        )
        self.assertFalse(metrics["run_finished_seen"])
        self.assertIsNone(metrics["possible_early_stop"])
        self.assertEqual(metrics["canonical_test_observations"][0]["status"], "unknown")

    # 功能：验证 pytest 等 ad-hoc command 只算普通 tool call，不算 canonical test
    # 设计：使用 bash started/finished 事件，避免把 stdout 或命令结果文本当成 canonical 依据
    def test_t7_ad_hoc_test_is_not_canonical(self) -> None:
        events = [
            _start("bash", "t7-pytest", {"command": "pytest -q"}),
            _finished("bash", "t7-pytest", returncode=0),
        ]
        metrics = collect_metrics(events)
        self.assertEqual(metrics["tool_call_count"], 1)
        self.assertEqual(metrics["canonical_test_runs"], 0)
        self.assertTrue(
            is_canonical_test_command(
                "bash",
                {
                    "command": (
                        r"D:\\Python312\\python.exe -m unittest discover -s tests "
                        '-p "test_public.py"'
                    )
                },
            )
        )

    # 功能：验证 canonical matcher 支持真实 shell wrapper 与重定向管道。
    # 设计：用真实 E02 命令覆盖引号、cd、stderr 重定向和 tail，并逐项锁定合法 segment 语义。
    def test_t11_shell_wrapped_canonical_commands_match(self) -> None:
        matching_commands = [
            'python -m unittest discover -s tests -p "test_public.py"',
            "python -m unittest discover -s tests -p test_public.py",
            'cd "C:/workspace" && python -m unittest discover -s tests -p "test_public.py"',
            'python -m unittest discover -s tests -p "test_public.py" 2>&1',
            'python -m unittest discover -s tests -p "test_public.py" -v',
            'python -m unittest discover -s tests -p "test_public.py" 2>&1 | tail -20',
            (
                'cd "C:/Users/chchxh/AppData/Local/Temp/workspace" && '
                'python -m unittest discover -s tests -p "test_public.py" '
                "2>&1 | tail -30"
            ),
            (
                'cd "C:/workspace" && PYTHONPATH="C:/workspace" '
                'python -m unittest discover -s tests -p "test_public.py"'
            ),
        ]
        for command in matching_commands:
            self.assertTrue(is_canonical_test_command("bash", {"command": command}), command)

    # 功能：验证 matcher 不把输出文本、注释、grep 或其它测试文件误认作 canonical test。
    # 设计：所有负例都包含 canonical 文本但没有可执行的 Python segment，直接锁定误报边界。
    def test_t12_textual_occurrences_and_other_tests_do_not_match(self) -> None:
        non_matching_commands = [
            'echo "python -m unittest discover -s tests -p test_public.py"',
            "printf 'python -m unittest discover -s tests -p test_public.py'",
            "python -m unittest discover -s tests -p test_other.py",
            "# python -m unittest discover -s tests -p test_public.py",
            'grep "python -m unittest discover -s tests -p test_public.py" README.md',
        ]
        for command in non_matching_commands:
            self.assertFalse(is_canonical_test_command("bash", {"command": command}), command)

    # 功能：验证 collector 按两次真实 canonical tool call 累计 runs，而不是只验证 helper。
    # 设计：使用最小 started/finished 事件序列，同时断言 runs 和 pass，覆盖完整 metric pipeline。
    def test_t13_two_canonical_calls_are_counted_by_collector(self) -> None:
        events = [
            _canonical_start("t13-test-1"),
            _finished("bash", "t13-test-1", returncode=0),
            _canonical_start("t13-test-2"),
            _finished("bash", "t13-test-2", returncode=0),
        ]
        metrics = collect_metrics(events)
        self.assertEqual(metrics["canonical_test_runs"], 2)
        self.assertEqual(metrics["canonical_test_pass_runs"], 2)

    # 功能：验证 collector 直接读取 Runtime 新增的顶层 exit_code
    # 设计：事件输出包含自然语言但不依赖它，pass/fail 必须只由结构化整数决定
    def test_t14_collector_reads_runtime_exit_code(self) -> None:
        events = [
            _canonical_start("t14-test-1"),
            _finished("bash", "t14-test-1", exit_code=0, output="OK"),
            _canonical_start("t14-test-2"),
            _finished("bash", "t14-test-2", exit_code=3, output="FAILED"),
        ]
        metrics = collect_metrics(events)
        self.assertEqual(
            [item["returncode"] for item in metrics["canonical_test_observations"]],
            [0, 3],
        )
        self.assertEqual(metrics["canonical_test_pass_runs"], 1)
        self.assertEqual(metrics["canonical_test_nonzero_runs"], 1)

    # 功能：验证 Phase 6J 的重复、无进展和时间点指标来自结构化事件状态。
    # 设计：同路径重复 read、同 generation 重复测试、重复写入与最终可回放实现各覆盖一次。
    def test_j1_efficiency_metrics_use_mechanical_state(self) -> None:
        events = [
            {"type": "step.started", "step": 1},
            _start("read_file", "j-read-1", {"path": "src.py"}),
            _finished("read_file", "j-read-1", output="def run():\n    return 1\n"),
            {"type": "step.finished", "step": 1},
            {"type": "step.started", "step": 2},
            _start("read_file", "j-read-2", {"path": "src.py"}),
            _finished("read_file", "j-read-2", output="def run():\n    return 1\n"),
            {"type": "step.finished", "step": 2},
            {"type": "step.started", "step": 3},
            _canonical_start("j-test-1"),
            _finished("bash", "j-test-1", returncode=0),
            {"type": "step.finished", "step": 3},
            {"type": "step.started", "step": 4},
            _canonical_start("j-test-2"),
            _finished("bash", "j-test-2", returncode=0),
            _start("write_file", "j-write-1", {"path": "src.py", "content": "fixed\n"}),
            _finished("write_file", "j-write-1"),
            {"type": "step.finished", "step": 4},
            {"type": "step.started", "step": 5},
            _start("write_file", "j-write-2", {"path": "src.py", "content": "fixed\n"}),
            _finished("write_file", "j-write-2"),
            {"type": "step.finished", "step": 5},
            {"type": "run.finished", "status": "success", "steps": 5},
        ]
        snapshot = {"texts": {"src.py": "def run():\n    return 1\n"}}
        final = {"texts": {"src.py": "fixed\n"}}
        metrics = collect_metrics(
            events,
            workspace=Path("C:/workspace"),
            max_steps=30,
            initial_snapshot=snapshot,
            final_snapshot=final,
            relevant_paths=["src.py"],
            implementation_paths=["src.py"],
        )
        self.assertEqual(metrics["duplicate_read_count"], 1)
        self.assertEqual(metrics["identical_command_repeat_count"], 1)
        self.assertEqual(metrics["redundant_test_run_count"], 1)
        self.assertEqual(metrics["no_op_mutation_count"], 1)
        self.assertGreaterEqual(metrics["no_progress_tool_call_count"], 2)
        self.assertEqual(metrics["first_relevant_file_found_step"], 1)
        self.assertEqual(metrics["first_mutation_step"], 4)
        self.assertEqual(metrics["first_correct_implementation_step"], 4)
        self.assertEqual(metrics["first_public_pass_step"], 3)
        self.assertEqual(metrics["final_mutation_step"], 5)
        self.assertEqual(metrics["final_verification_step"], 4)
        self.assertEqual(metrics["normal_finish_step"], 5)
        self.assertFalse(metrics["max_steps_reached"])

    # 功能：验证第 30 轮 forced final turn 被单独标记为 max-step 边界。
    # 设计：Runtime status=success 不能覆盖 final-turn 无 normal finish 的 Eval 事实。
    def test_j2_final_turn_is_not_normal_finish(self) -> None:
        metrics = collect_metrics(
            [
                {"type": "step.started", "step": 30},
                {"type": "step.finished", "step": 30},
                {"type": "run.finished", "status": "success", "steps": 30},
            ],
            max_steps=30,
        )
        self.assertTrue(metrics["max_steps_reached"])
        self.assertFalse(metrics["normal_finish"])
        self.assertIsNone(metrics["normal_finish_step"])

    # 功能：区分首次合理缺失路径探测与重复坏路径。
    # 设计：相同结构化缺失错误出现两次，第一次只计 attempt，第二次另计 repeated。
    def test_j3_failed_path_metrics_distinguish_first_probe(self) -> None:
        events = [
            {"type": "step.started", "step": 1},
            _start("read_file", "j-missing-1", {"path": "missing.py"}),
            {
                **_failed("read_file", "j-missing-1"),
                "error_message": "File not found: missing.py",
            },
            {"type": "step.finished", "step": 1},
            {"type": "step.started", "step": 2},
            _start("read_file", "j-missing-2", {"path": "missing.py"}),
            {
                **_failed("read_file", "j-missing-2"),
                "error_message": "File not found: missing.py",
            },
            {"type": "step.finished", "step": 2},
        ]
        metrics = collect_metrics(events)
        self.assertEqual(metrics["failed_path_attempt_count"], 2)
        self.assertEqual(metrics["repeated_bad_path_count"], 1)

    # 功能：权限请求计数与仍未收敛的 pending 数量独立记录，不依赖 responder 决策数。
    # 设计：成功 unattended 轨迹应为 0/0；出现 requested 且未终结时保留事实证据。
    def test_t8_permission_invariant_metrics(self) -> None:
        clean = collect_metrics([])
        self.assertEqual(clean["permission_requested_count"], 0)
        self.assertEqual(clean["pending_permissions"], 0)

        breached = collect_metrics([_permission_event("permission.requested", "p1")])
        self.assertEqual(breached["permission_requested_count"], 1)
        self.assertEqual(breached["pending_permissions"], 1)

        resolved = collect_metrics(
            [
                _permission_event("permission.requested", "p2"),
                _permission_event("permission.granted", "p2"),
            ]
        )
        self.assertEqual(resolved["permission_requested_count"], 1)
        self.assertEqual(resolved["pending_permissions"], 0)

    # 功能：验证同路径 read-back 成功而不同路径 read-back 失败
    # 设计：分别构造两个独立轨迹，锁定 path-level 语义且不引入内容或 region 分析
    def test_t8_read_after_write_is_path_level(self) -> None:
        same_path = [
            _start("write_file", "t8-write", {"path": "a.py"}),
            _finished("write_file", "t8-write"),
            _start("read_file", "t8-read", {"path": "a.py"}),
            _finished("read_file", "t8-read"),
        ]
        other_path = [
            _start("write_file", "t8-write-other", {"path": "a.py"}),
            _finished("write_file", "t8-write-other"),
            _start("read_file", "t8-read-other", {"path": "b.py"}),
            _finished("read_file", "t8-read-other"),
        ]
        self.assertTrue(collect_metrics(same_path)["read_after_write"])
        self.assertFalse(collect_metrics(other_path)["read_after_write"])

    # 功能：验证独立 metrics 文件能驱动 verify_case 并写入最终 result.json
    # 设计：使用临时真实 E01 workspace，检查自动 run_finished_seen 与 mutation_generation 接线
    def test_t9_verify_consumes_independent_metrics(self) -> None:
        run_id = "unit-trajectory-metrics-verify"
        prepared = create_run("E01", run_id, "oracle")
        result_dir = RESULTS_ROOT / run_id / "E01"
        metrics_path = result_dir / "trajectory_metrics.json"
        try:
            metrics = {
                "steps": 1,
                "tool_call_count": 1,
                "tool_call_failed_count": 0,
                "recovery_count": 0,
                "mutation_generation": 1,
                "canonical_test_runs": 1,
                "canonical_test_nonzero_runs": 0,
                "canonical_test_pass_runs": 1,
                "canonical_test_observations": [
                    {"status": "pass", "returncode": 0, "mutation_generation": 1}
                ],
                "read_after_write": True,
                "possible_early_stop": False,
                "run_finished_seen": True,
            }
            metrics_path.write_text(json.dumps(metrics), encoding="utf-8")
            result = verify(
                result_dir / "config.json",
                agent_finished=True,
                trajectory_metrics_path=metrics_path,
            )
            self.assertEqual(result["metrics"], metrics)
            self.assertTrue(result["execution"]["run_finished_seen"])
            saved = json.loads((result_dir / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["metrics"]["mutation_generation"], 1)
        finally:
            shutil.rmtree(Path(str(prepared["workspace"])).parent, ignore_errors=True)
            shutil.rmtree(result_dir.parent, ignore_errors=True)

    # 功能：Local RTA 的 permission requested 轨迹统一分类为基础设施中断。
    # 设计：即使 verifier 结果可通过，也不能把 unattended invariant breach 计入 Agent 失败。
    def test_t10_unattended_permission_breach_is_infra_abort(self) -> None:
        run_id = "unit-unattended-permission-invariant"
        prepared = create_run("E01", run_id, "agent")
        result_dir = RESULTS_ROOT / run_id / "E01"
        metrics_path = result_dir / "trajectory_metrics.json"
        try:
            metrics_path.write_text(
                json.dumps(
                    {
                        "permission_requested_count": 1,
                        "pending_permissions": 1,
                        "canonical_test_observations": [],
                        "run_finished_seen": True,
                    }
                ),
                encoding="utf-8",
            )
            result = verify(
                result_dir / "config.json",
                agent_finished=True,
                trajectory_metrics_path=metrics_path,
            )
            self.assertEqual(result["final_outcome"], "INFRA_ABORT")
            self.assertEqual(
                result["execution"]["termination_reason"],
                "unattended_permission_invariant_violation",
            )
        finally:
            shutil.rmtree(Path(str(prepared["workspace"])).parent, ignore_errors=True)
            shutil.rmtree(result_dir.parent, ignore_errors=True)
