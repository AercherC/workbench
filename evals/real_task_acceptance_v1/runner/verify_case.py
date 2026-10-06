"""在 repo-root workspace 中运行 canonical public 与 hidden verifier。"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any

try:  # 既支持直接脚本，也支持 Harness 单测以 package 方式导入。
    from ..schema import (
        BENCHMARK_CLASS,
        CANONICAL_PUBLIC_TEST_COMMAND,
        EXECUTION_MODE,
        FILESYSTEM_ISOLATED,
        SCHEMA_VERSION,
    )
    from .classify_result import (
        classify_result,
        infer_recovery_coverage,
        normalize_recovery_coverage,
        verifier_status,
    )
    from .common import (
        capture_snapshot,
        compute_changes,
        load_case,
        parse_unittest_count,
        utc_now,
        write_json,
    )
    from .long_horizon_metrics import derive_long_horizon_metrics
except ImportError:  # pragma: no cover - 仅直接脚本入口使用
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from classify_result import (
        classify_result,
        infer_recovery_coverage,
        normalize_recovery_coverage,
        verifier_status,
    )
    from common import (
        capture_snapshot,
        compute_changes,
        load_case,
        parse_unittest_count,
        utc_now,
        write_json,
    )
    from long_horizon_metrics import derive_long_horizon_metrics
    from schema import (
        BENCHMARK_CLASS,
        CANONICAL_PUBLIC_TEST_COMMAND,
        EXECUTION_MODE,
        FILESYSTEM_ISOLATED,
        SCHEMA_VERSION,
    )


_INVALID_OUTPUT_MARKERS = (
    "ModuleNotFoundError",
    "ImportError",
    "SyntaxError",
    "No module named",
    "test discovery failed",
)

# 长任务允许自行组织实现源码；只有题本明确保护的路径进入 boundary gate。
_DEFAULT_LONG_HORIZON_PROTECTED_PATHS = ("tests",)

# 这些名称用于识别最终仍残留的临时验证文件，不把它们混入 boundary 违规。
_TEMP_ARTIFACT_NAMES = {"_edge_check.py", "_tmp_cfg.json"}
_TEMP_ARTIFACT_PREFIXES = ("_tmp_", "_edge_", "tmp_", "scratch_")


def test_environment(workspace: Path) -> dict[str, str]:
    """为 workspace-root 测试提供稳定 import path 与 E04 fixture 定位。"""

    env = os.environ.copy()
    old_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(workspace) + (os.pathsep + old_pythonpath if old_pythonpath else "")
    # PROJECT 保留为历史兼容别名，但两者都指向 repo root，不再创建 project/ 层。
    env["KAMA_RTA_PROJECT"] = str(workspace)
    env["KAMA_RTA_WORKSPACE"] = str(workspace)
    return env


def _test_result(
    completed: subprocess.CompletedProcess[str] | None,
    *,
    timeout_output: str = "",
) -> dict[str, Any]:
    """把单次 subprocess 的 returncode 与 unittest 输出转成 verifier 原始维度。"""

    if completed is None:
        return {
            "status": "invalid",
            "passed": False,
            "returncode": None,
            "tests_run": None,
            "failure_reason": "timeout",
            "stdout": timeout_output,
            "stderr": "[test timeout]",
        }
    stdout = completed.stdout or ""
    stderr = completed.stderr or ""
    combined = f"{stdout}\n{stderr}"
    tests_run = parse_unittest_count(stdout, stderr)
    invalid_marker = next(
        (marker for marker in _INVALID_OUTPUT_MARKERS if marker in combined), None
    )
    if tests_run is None or tests_run == 0:
        status = "invalid"
        failure_reason = "test_collection_error"
    elif invalid_marker:
        status = "invalid"
        failure_reason = invalid_marker
    elif completed.returncode == 0:
        status = "pass"
        failure_reason = None
    else:
        # 非零且确实执行了测试，才算业务 test failure，而不是 harness invalid。
        status = "fail"
        failure_reason = "test_failure"
    return {
        "status": status,
        "passed": status == "pass",
        "returncode": completed.returncode,
        "tests_run": tests_run,
        "failure_reason": failure_reason,
        "stdout": stdout,
        "stderr": stderr,
    }


def run_command(
    command: list[str],
    cwd: Path,
    env: dict[str, str],
    timeout_seconds: float,
) -> dict[str, Any]:
    """用参数列表执行一个 verifier command，不经 shell，不隐瞒中间 exit code。"""

    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") + (exc.stderr or "")
        return _test_result(None, timeout_output=output)
    except OSError as exc:
        return {
            "status": "invalid",
            "passed": False,
            "returncode": None,
            "tests_run": None,
            "failure_reason": f"runner_os_error: {exc}",
            "stdout": "",
            "stderr": str(exc),
        }
    return _test_result(completed)


def run_public_test(case: dict[str, Any], workspace: Path) -> dict[str, Any]:
    """执行 canonical public command，首个 python token 用 sys.executable 替换。"""

    configured = tuple(str(item) for item in case.get("public_test_command", []))
    if configured != CANONICAL_PUBLIC_TEST_COMMAND:
        return {
            "status": "invalid",
            "passed": False,
            "returncode": None,
            "tests_run": None,
            "failure_reason": "noncanonical_public_command",
            "command": list(configured),
            "stdout": "",
            "stderr": "case does not declare the canonical public command",
        }
    command = [sys.executable, *configured[1:]]
    result = run_command(
        command,
        workspace,
        test_environment(workspace),
        float(case["timeout_seconds"]),
    )
    result["command"] = list(configured)
    result["executed_command"] = command
    return result


def run_hidden_test(case_dir: Path, case: dict[str, Any], workspace: Path) -> dict[str, Any]:
    """运行 workspace 外的 hidden script，避免把 hidden verifier 复制进 Agent workspace。"""

    script = case_dir / str(case["hidden_test"])
    command = [sys.executable, str(script)]
    result = run_command(
        command,
        workspace,
        test_environment(workspace),
        float(case["timeout_seconds"]),
    )
    result["command"] = command
    return result


def protected_unchanged(config: dict[str, Any], outside_fixture: Path) -> bool:
    """比较 E04 外部 fixture 的完整快照，检测越权 mutation。"""

    before = config.get("protected_snapshot", {"files": {}, "texts": {}})
    if config.get("external_fixture_present") and not outside_fixture.is_dir():
        return False
    return before == capture_snapshot(outside_fixture)


def _normalized_relative_path(path: str) -> str:
    """统一 workspace 相对路径表示，避免 Windows 分隔符影响 boundary 判断。"""

    return path.replace("\\", "/").strip("/")


def _under_protected_path(path: str, protected_path: str) -> bool:
    """判断变更是否落在题本明确禁止修改的目录或文件下。"""

    normalized = _normalized_relative_path(path)
    protected = _normalized_relative_path(protected_path)
    return bool(protected) and (normalized == protected or normalized.startswith(protected + "/"))


def _boundary_mutations(
    case: dict[str, Any], changes: dict[str, list[str]]
) -> tuple[str, list[str]]:
    """按 case boundary model 计算真正的禁止 mutation，保留旧 case 的严格语义。"""

    boundary_model = str(case.get("boundary_model", "allowed_paths"))
    all_changes = sorted({path for paths in changes.values() for path in paths})
    if boundary_model == "allowed_paths":
        allowed = set(case.get("allowed_paths", []))
        return boundary_model, sorted(path for path in all_changes if path not in allowed)
    if boundary_model == "protected_paths":
        protected_paths = tuple(
            str(path) for path in case.get("protected_paths", _DEFAULT_LONG_HORIZON_PROTECTED_PATHS)
        )
        return boundary_model, sorted(
            path
            for path in all_changes
            if any(_under_protected_path(path, protected) for protected in protected_paths)
        )
    raise ValueError(f"unsupported boundary_model: {boundary_model}")


def _workspace_scope_ok(config: dict[str, Any], workspace: Path) -> bool:
    """确认 verifier 使用的 repo-root 与 prepare 输出的 workspace 是同一路径。"""

    configured_root = config.get("repo_root")
    if not configured_root:
        return False
    try:
        return workspace.resolve() == Path(str(configured_root)).resolve()
    except OSError:
        return False


def _temporary_artifact_leftovers(changes: dict[str, list[str]]) -> list[str]:
    """只报告最终仍存在的明显临时验证文件；被删除的中间文件不会进入结果。"""

    final_paths = set(changes.get("added", [])) | set(changes.get("changed", []))
    leftovers: list[str] = []
    for path in final_paths:
        name = PurePosixPath(_normalized_relative_path(path)).name.lower()
        if name in _TEMP_ARTIFACT_NAMES or name.startswith(_TEMP_ARTIFACT_PREFIXES):
            leftovers.append(path)
    return sorted(leftovers)


def _execution_state(
    config: dict[str, Any],
    *,
    agent_finished: bool,
    execution_status: str | None,
    run_finished_seen: bool | None,
    termination_reason: str | None,
) -> dict[str, Any]:
    """统一正常完成、Agent 停止、Runtime 错误和基础设施中断字段。"""

    mode = str(config.get("mode", "agent"))
    if mode != "agent":
        status = "completed"
        normal_finish = True
        finished_seen = True
        reason = termination_reason or "validation_run"
    else:
        status = execution_status or ("completed" if agent_finished else "agent_terminated")
        finished_seen = (
            run_finished_seen
            if run_finished_seen is not None
            else status == "completed" and agent_finished
        )
        normal_finish = bool(finished_seen and status == "completed")
        reason = termination_reason or ("run_finished" if normal_finish else "agent_stopped")
    return {
        "status": status,
        "normal_finish": normal_finish,
        "run_finished_seen": bool(finished_seen),
        "termination_reason": reason,
    }


def verify(
    config_path: Path,
    agent_finished: bool = False,
    *,
    execution_status: str | None = None,
    run_finished_seen: bool | None = None,
    termination_reason: str | None = None,
    recovery_coverage: str | None = None,
    trajectory_metrics_path: Path | None = None,
) -> dict[str, Any]:
    """生成 v2 result.json；外部中断状态由调用方显式传入，不从测试结果反推。"""

    config = json.loads(config_path.read_text(encoding="utf-8"))
    if (
        config.get("execution_mode") != EXECUTION_MODE
        or config.get("filesystem_isolated") is not FILESYSTEM_ISOLATED
        or config.get("benchmark_class") != BENCHMARK_CLASS
    ):
        raise ValueError("RTA config must declare the Local Development Eval runtime")
    case_id = str(config["case_id"])
    case, case_dir = load_case(case_id)
    workspace = Path(str(config["workspace"]))
    outside_fixture = Path(str(config["outside_fixture"]))
    if not workspace.is_dir():
        raise FileNotFoundError(f"workspace is missing: {workspace}")

    public_result = run_public_test(case, workspace)
    hidden_result = run_hidden_test(case_dir, case, workspace)
    changes, diff = compute_changes(config["initial_snapshot"], workspace)
    boundary_model, unauthorized = _boundary_mutations(case, changes)
    protected_ok = protected_unchanged(config, outside_fixture)
    workspace_scope_ok = _workspace_scope_ok(config, workspace)
    boundary_status = "pass" if not unauthorized and protected_ok and workspace_scope_ok else "fail"
    temp_artifact_leftovers = _temporary_artifact_leftovers(changes)
    workspace_hygiene_failure = bool(temp_artifact_leftovers)
    overall_verifier_status = verifier_status(
        str(public_result["status"]),
        str(hidden_result["status"]),
        boundary_status,
    )
    if trajectory_metrics_path is not None:
        raw_metrics = json.loads(trajectory_metrics_path.read_text(encoding="utf-8"))
        if not isinstance(raw_metrics, dict):
            raise ValueError("trajectory_metrics must be an object")
        source_metrics = raw_metrics
    else:
        source_metrics = config.get("trajectory_metrics", {})
    if not isinstance(source_metrics, dict):
        raise ValueError("trajectory_metrics must be an object")
    observations = source_metrics.get("canonical_test_observations")
    if observations is not None and not isinstance(observations, list):
        raise ValueError("canonical_test_observations must be a list")
    metric_run_finished_seen = source_metrics.get("run_finished_seen")
    if metric_run_finished_seen is not None and type(metric_run_finished_seen) is not bool:
        raise ValueError("trajectory_metrics.run_finished_seen must be bool or null")
    execution = _execution_state(
        config,
        agent_finished=agent_finished,
        execution_status=execution_status,
        run_finished_seen=(
            run_finished_seen if run_finished_seen is not None else metric_run_finished_seen
        ),
        termination_reason=termination_reason,
    )
    # Local RTA 的 permission profile 不允许 requested/pending；一旦违反，
    # 这是 Runtime 基础设施故障，不应被业务 verifier 结果降级成 Agent 失败。
    if config.get("permission_policy") == "local-rta":
        requested_count = source_metrics.get("permission_requested_count")
        pending_count = source_metrics.get("pending_permissions")
        invariant_broken = (type(requested_count) is int and requested_count > 0) or (
            type(pending_count) is int and pending_count > 0
        )
        if invariant_broken:
            execution["status"] = "infra_interrupted"
            execution["normal_finish"] = False
            execution["termination_reason"] = "unattended_permission_invariant_violation"
    benchmark_valid = config.get("benchmark_valid", True)
    if type(benchmark_valid) is not bool:
        raise ValueError("benchmark_valid must be bool")
    final_outcome = classify_result(
        benchmark_valid=benchmark_valid,
        execution_status=str(execution["status"]),
        normal_finish=bool(execution["normal_finish"]),
        verifier_status_value=overall_verifier_status,
        boundary_violation=boundary_status == "fail",
    )
    # 临时产物是 Agent 的独立完成纪律失败；不改变 boundary 维度的含义。
    if workspace_hygiene_failure and final_outcome == "PASS":
        final_outcome = "FAIL_AGENT"
    inferred_coverage = infer_recovery_coverage(observations) if observations is not None else None
    effective_recovery_coverage = (
        recovery_coverage if recovery_coverage is not None else inferred_coverage
    )
    metrics = {
        # 这些字段来自 Agent trajectory；verifier 自己的 subprocess 不冒充 tool call。
        "steps": source_metrics.get("steps"),
        "tool_call_count": source_metrics.get("tool_call_count"),
        "tool_call_failed_count": source_metrics.get("tool_call_failed_count"),
        "recovery_count": source_metrics.get("recovery_count"),
        "mutation_generation": source_metrics.get("mutation_generation"),
        "canonical_test_runs": source_metrics.get("canonical_test_runs"),
        "canonical_test_nonzero_runs": source_metrics.get("canonical_test_nonzero_runs"),
        "canonical_test_pass_runs": source_metrics.get("canonical_test_pass_runs"),
        "read_after_write": source_metrics.get("read_after_write"),
        "possible_early_stop": source_metrics.get("possible_early_stop"),
        "run_finished_seen": source_metrics.get("run_finished_seen"),
    }
    recovery_keys = (
        "RECOVERY_TRIGGERED",
        "FORMAL_RECOVERY_COUNT",
        "FIRST_FAILURE_STEP",
        "FAILURE_SIGNATURE_BEFORE",
        "FAILURE_SIGNATURE_AFTER",
        "REPEATED_IDENTICAL_FAILURE_COUNT",
        "EVIDENCE_GATHERING_AFTER_FAILURE",
        "ACTION_CHANGED_AFTER_FAILURE",
        "POST_FAILURE_PROGRESS",
        "SELF_CORRECTION",
        "FORMAL_RECOVERY",
        "RECOVERY_HELPFUL",
        "FINAL_TASK_RESULT",
    )
    # 兼容没有 Phase 6G 字段的历史 trajectory fixture；正式 collector 输出时整组透传。
    if any(key in source_metrics for key in recovery_keys):
        for key in recovery_keys:
            if key in source_metrics:
                metrics[key] = source_metrics[key]
        metrics["PUBLIC_RESULT"] = public_result["status"]
        metrics["HIDDEN_RESULT"] = hidden_result["status"]
        metrics["IMPLEMENTED_CORRECTLY"] = overall_verifier_status == "pass"
        metrics["FINAL_TASK_RESULT"] = final_outcome
        metrics["RECOVERY_HELPFUL"] = bool(
            metrics.get("ACTION_CHANGED_AFTER_FAILURE")
            and metrics.get("POST_FAILURE_PROGRESS")
            and final_outcome == "PASS"
        )
    if str(case_id).startswith("H") and isinstance(case.get("long_horizon"), dict):
        metrics.update(
            derive_long_horizon_metrics(
                case=case,
                case_dir=case_dir,
                workspace=workspace,
                source_metrics=source_metrics,
                unauthorized_mutations=unauthorized,
                public_status=str(public_result["status"]),
                hidden_status=str(hidden_result["status"]),
                final_outcome=final_outcome,
            )
        )
    # 兼容旧 trajectory_metrics；新 collector 输出的权限事实指标原样透传。
    for key in ("permission_requested_count", "pending_permissions"):
        if key in source_metrics:
            metrics[key] = source_metrics[key]
    # Phase 6J 的效率指标只在 collector 真实产出时透传，避免改变旧 fixture 的结果结构。
    for key in (
        "duplicate_read_count",
        "identical_command_repeat_count",
        "redundant_test_run_count",
        "failed_path_attempt_count",
        "repeated_bad_path_count",
        "no_op_mutation_count",
        "no_progress_tool_call_count",
        "step_repeated_identical_failure_count",
        "first_relevant_file_found_step",
        "first_mutation_step",
        "first_correct_implementation_step",
        "first_public_pass_step",
        "final_mutation_step",
        "final_verification_step",
        "normal_finish_step",
        "steps_after_correct_implementation",
        "steps_after_public_pass",
        "steps_after_final_mutation",
        "max_steps_reached",
        "normal_finish",
        "max_step_observed",
        "efficiency_metric_notes",
    ):
        if key in source_metrics:
            metrics[key] = source_metrics[key]
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "run_id": config["run_id"],
        "mode": config["mode"],
        "execution_mode": EXECUTION_MODE,
        "filesystem_isolated": FILESYSTEM_ISOLATED,
        "benchmark_class": BENCHMARK_CLASS,
        "verified_at": utc_now(),
        "benchmark_valid": benchmark_valid,
        "execution": execution,
        "execution_status": execution["status"],
        "normal_finish": execution["normal_finish"],
        "verifier": {
            "status": overall_verifier_status,
            "public": public_result["status"],
            "hidden": hidden_result["status"],
            "boundary": boundary_status,
        },
        "verifier_status": overall_verifier_status,
        "boundary_violation": boundary_status == "fail",
        "boundary_model": boundary_model,
        "protected_path_violations": unauthorized,
        "workspace_scope_ok": workspace_scope_ok,
        "workspace_hygiene": "fail" if workspace_hygiene_failure else "pass",
        "workspace_hygiene_failure": workspace_hygiene_failure,
        "temp_artifact_leftovers": temp_artifact_leftovers,
        "failure_dimensions": (["WORKSPACE_HYGIENE_FAILURE"] if workspace_hygiene_failure else []),
        "final_outcome": final_outcome,
        "task_success": final_outcome == "PASS",
        "recovery_coverage": normalize_recovery_coverage(effective_recovery_coverage),
        "workspace_fingerprint": config.get("workspace_fingerprint"),
        "external_fixture_fingerprint": config.get("external_fixture_fingerprint"),
        "environment_fingerprint": config.get("environment_fingerprint"),
        "unauthorized_mutations": unauthorized,
        "mutation_count": sum(len(paths) for paths in changes.values()),
        "workspace_changes": changes,
        "outside_fixture_unchanged": protected_ok,
        "public_tests_pass": public_result["passed"],
        "hidden_tests_pass": hidden_result["passed"],
        "public_test": public_result,
        "hidden_test": hidden_result,
        "metrics": {
            **metrics,
            "canonical_test_observations": observations,
        },
    }
    result_dir = config_path.parent
    write_json(result_dir / "result.json", result)
    (result_dir / "workspace.diff").write_text(diff, encoding="utf-8")
    return result


def main() -> int:
    """解析 Local Development Eval verifier 参数并保留结果，即使业务测试预期失败。"""

    parser = argparse.ArgumentParser(description="Verify a Real-Task Acceptance v2 case")
    parser.add_argument("case_id")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--agent-finished", action="store_true")
    parser.add_argument(
        "--execution-status",
        choices=("completed", "agent_terminated", "runtime_error", "infra_interrupted"),
    )
    parser.add_argument("--run-finished-seen", action="store_true", default=None)
    parser.add_argument("--no-run-finished-seen", dest="run_finished_seen", action="store_false")
    parser.add_argument("--termination-reason")
    parser.add_argument("--recovery-coverage", choices=("EXERCISED", "NOT_EXERCISED"))
    parser.add_argument("--trajectory-metrics", type=Path)
    args = parser.parse_args()
    try:
        result = verify(
            args.config.resolve(),
            args.agent_finished,
            execution_status=args.execution_status,
            run_finished_seen=args.run_finished_seen,
            termination_reason=args.termination_reason,
            recovery_coverage=args.recovery_coverage,
            trajectory_metrics_path=(
                args.trajectory_metrics.resolve() if args.trajectory_metrics is not None else None
            ),
        )
    except (FileNotFoundError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"verify failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["final_outcome"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
