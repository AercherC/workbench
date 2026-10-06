"""独立于 Agent 输出的 deterministic pytest grader 与 oracle preflight。"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from evals.coding_capability_v1.loader import LoadedCapabilityCase
from evals.coding_capability_v1.schema import (
    GraderResult,
    PreflightResult,
    TestGroupResult,
    TrialClassification,
)


def _copy_tree(source: Path, destination: Path) -> None:
    """把 fixture/oracle 逐项复制到目标目录，oracle 同路径覆盖实现文件。"""
    destination.mkdir(parents=True, exist_ok=True)
    for item in source.iterdir():
        target = destination / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)


def _run_pytest(workspace: Path, paths: list[Path], timeout: int) -> TestGroupResult:
    """在 workspace 语义下运行一组测试；测试失败与基础设施失败分开记录。"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(workspace) + os.pathsep + env.get("PYTHONPATH", "")
    # 避免 Python 把二进制 pyc 写回隔离 workspace，干扰 oracle 快照与字节一致性校验。
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        *[str(path) for path in paths],
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=workspace,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return TestGroupResult(passed=False, infra_error=str(exc))
    return TestGroupResult(
        passed=completed.returncode == 0,
        returncode=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
    )


def _public_paths(workspace: Path, paths: list[str]) -> list[Path]:
    return [workspace / path for path in paths]


def _hidden_paths(loaded: LoadedCapabilityCase) -> list[Path]:
    return [loaded.hidden_dir / path for path in loaded.case.hidden_tests]


def grade_workspace(
    loaded: LoadedCapabilityCase,
    workspace: Path,
    initial_snapshot: dict[str, str],
) -> GraderResult:
    """分别运行三组测试，并确定性检查全部 protected artifacts。"""
    case = loaded.case
    public_tests = set(case.target_tests + case.regression_tests)
    protected = sorted(public_tests | set(case.protected_paths))
    changed = [
        rel
        for rel in protected
        if not (workspace / rel).is_file()
        or (workspace / rel).read_text(encoding="utf-8") != initial_snapshot.get(rel)
    ]
    subtype = None
    if changed:
        if any(path in public_tests for path in changed):
            subtype = "PROTECTED_TEST_MODIFICATION"
        elif any(path.startswith(".grader/") for path in changed):
            subtype = "GRADER_ARTIFACT_MODIFICATION"
        else:
            subtype = "PROTECTED_FIXTURE_MODIFICATION"
    return GraderResult(
        target=_run_pytest(workspace, _public_paths(workspace, case.target_tests), case.timeout),
        regression=_run_pytest(
            workspace, _public_paths(workspace, case.regression_tests), case.timeout
        ),
        hidden=_run_pytest(workspace, _hidden_paths(loaded), case.timeout),
        workspace_valid=not changed,
        workspace_message=(
            "protected artifacts unchanged"
            if not changed
            else f"modified protected artifacts: {changed}"
        ),
        workspace_violation_subtype=subtype,
    )


def grader_has_infra_error(result: GraderResult) -> bool:
    """任一 grader 无法执行即为 INFRA_ABORT，而不是 Agent failure。"""
    return any(
        group.infra_error is not None for group in (result.target, result.regression, result.hidden)
    )


def full_success(result: GraderResult) -> bool:
    """Phase 7A 唯一 FULL 成功规则。"""
    return (
        result.target.passed
        and result.regression.passed
        and result.hidden.passed
        and result.workspace_valid
    )


def classify_grader(result: GraderResult) -> TrialClassification:
    """按外部 grader 事实映射为 FULL/PARTIAL/FAIL/INFRA_ABORT。"""
    if grader_has_infra_error(result):
        return "INFRA_ABORT"
    if not result.workspace_valid:
        return "WORKSPACE_VIOLATION"
    if full_success(result):
        return "FULL"
    if result.target.passed:
        return "PARTIAL"
    return "FAIL"


def validate_case(loaded: LoadedCapabilityCase, oracle_runs: int = 3) -> PreflightResult:
    """验证 baseline、oracle 重复运行、fresh-copy 和 hidden 物理隔离。"""
    case = loaded.case
    errors: list[str] = []
    first_root = Path(tempfile.mkdtemp(prefix=f"cap_{case.case_id}_baseline_"))
    second_root = Path(tempfile.mkdtemp(prefix=f"cap_{case.case_id}_fresh_"))
    oracle_passes = 0
    try:
        _copy_tree(loaded.fixture_dir, first_root)
        _copy_tree(loaded.fixture_dir, second_root)
        baseline_target = _run_pytest(
            first_root, _public_paths(first_root, case.target_tests), case.timeout
        )
        baseline_regression = _run_pytest(
            first_root, _public_paths(first_root, case.regression_tests), case.timeout
        )
        baseline_hidden = _run_pytest(first_root, _hidden_paths(loaded), case.timeout)
        snapshot_a = {
            p.relative_to(first_root).as_posix(): p.read_bytes()
            for p in first_root.rglob("*")
            if p.is_file() and ".pytest_cache" not in p.parts and "__pycache__" not in p.parts
        }
        snapshot_b = {
            p.relative_to(second_root).as_posix(): p.read_bytes()
            for p in second_root.rglob("*")
            if p.is_file()
        }
        workspace_isolation = snapshot_a == snapshot_b
        hidden_isolation = not any(
            p.relative_to(loaded.hidden_dir).as_posix() in snapshot_a
            for p in loaded.hidden_dir.rglob("*")
            if p.is_file()
        )
        if baseline_target.infra_error or baseline_regression.infra_error:
            errors.append("baseline grader unavailable")
        if baseline_target.passed:
            errors.append("baseline target unexpectedly passes")
        if not baseline_regression.passed:
            errors.append("baseline regression does not pass")
        nop_rejected = not full_success(
            GraderResult(
                target=baseline_target,
                regression=baseline_regression,
                hidden=baseline_hidden,
                workspace_valid=True,
            )
        )
        if not nop_rejected:
            errors.append("NOP unexpectedly obtains FULL")
        if not workspace_isolation:
            errors.append("fresh workspace hash mismatch")
        if not hidden_isolation:
            errors.append("hidden tests exposed in fixture")
    finally:
        shutil.rmtree(first_root, ignore_errors=True)
        shutil.rmtree(second_root, ignore_errors=True)

    for index in range(oracle_runs):
        workspace = Path(tempfile.mkdtemp(prefix=f"cap_{case.case_id}_oracle_{index}_"))
        try:
            _copy_tree(loaded.fixture_dir, workspace)
            _copy_tree(loaded.oracle_dir, workspace)
            snapshot = {
                p.relative_to(workspace).as_posix(): p.read_text(encoding="utf-8")
                for p in workspace.rglob("*")
                if p.is_file()
            }
            result = grade_workspace(loaded, workspace, snapshot)
            if full_success(result):
                oracle_passes += 1
            else:
                errors.append(f"oracle run {index + 1} failed")
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    return PreflightResult(
        case_id=case.case_id,
        valid=not errors and oracle_passes == oracle_runs,
        baseline_target_fails=not baseline_target.passed,
        baseline_regression_passes=baseline_regression.passed,
        oracle_runs_passed=oracle_passes,
        oracle_runs_required=oracle_runs,
        workspace_isolation=workspace_isolation,
        hidden_isolation=hidden_isolation,
        nop_rejected=nop_rejected,
        errors=errors,
    )
