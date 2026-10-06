"""验证 worker 父进程异常与超时只在控制目录落盘并能归档。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import evals.kama_eval.agent.direct_subprocess as direct_subprocess
from evals.kama_eval.environment.base import TrialEnvironment
from evals.kama_eval.execution_diagnostics import archive_workspace_diagnostics
from evals.kama_eval.loader import discover_cases
from evals.kama_eval.schema import EvalCase, TrialLimits


# 构造不会触发真实 Provider 的最小 worker 请求用例。
def _case() -> EvalCase:
    return EvalCase(id="OFFLINE", suite="test", turns=[], limits=TrialLimits(timeout_seconds=1))


# 构造彼此独立的 Agent workspace 和评测控制目录。
def _environment(tmp_path: Path) -> TrialEnvironment:
    workspace = tmp_path / "workspace"
    control_dir = tmp_path / "control"
    workspace.mkdir()
    control_dir.mkdir()
    return TrialEnvironment(workspace=workspace, control_dir=control_dir)


# 功能：验证控制证据与真实 hidden grader 源文件分开且可归档。
# 设计：用含 grader 目录的 case 替身启动失败，不运行 worker 或 Provider，并检查请求载荷。
@pytest.mark.asyncio
async def test_worker_spawn_error_is_archived_from_control_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _environment(tmp_path)
    loaded = next(case for case in discover_cases() if case.grader_dir is not None)
    assert loaded.grader_dir is not None
    grader_file = next(path for path in loaded.grader_dir.rglob("*") if path.is_file())

    async def fail_spawn(*_args: object, **_kwargs: object) -> object:
        raise OSError("offline worker spawn")

    monkeypatch.setattr(direct_subprocess.asyncio, "create_subprocess_exec", fail_spawn)
    with pytest.raises(direct_subprocess.WorkerExecutionError) as caught:
        await direct_subprocess.DirectSubprocessAgentAdapter().run(loaded.case, env)

    assert env.control_dir is not None
    assert not env.control_dir.resolve().is_relative_to(env.workspace.resolve())
    diagnostic_path = env.control_dir / ".eval_execution_diagnostics.jsonl"
    marker_path = env.control_dir / ".eval_worker_exit.json"
    assert diagnostic_path.is_file() and marker_path.is_file()
    assert not (env.workspace / diagnostic_path.name).exists()
    assert not (env.workspace / marker_path.name).exists()
    request_path = env.control_dir / "request.json"
    request_text = request_path.read_text(encoding="utf-8")
    assert "grader_dir" not in request_text
    assert str(loaded.grader_dir.resolve()) not in request_text
    assert str(grader_file.resolve()) not in request_text
    control_files = [path.resolve() for path in env.control_dir.rglob("*") if path.is_file()]
    assert grader_file.resolve() not in control_files

    artifact = tmp_path / "artifact"
    fact = archive_workspace_diagnostics(
        env.workspace, artifact, caught.value, control_dir=env.control_dir
    )
    archived_marker = json.loads((artifact / "worker_exit.json").read_text(encoding="utf-8"))
    assert fact["execution_outcome"] == "HARNESS_ERROR"
    assert archived_marker["execution_outcome"] == "HARNESS_ERROR"
    assert (artifact / "execution_diagnostics.jsonl").is_file()


# 功能：验证 trial 超时的父进程 marker、诊断和会话证据均从 control_dir 归档。
# 设计：假 worker 立即报告超时并由本地终止替身收尾，不创建任何外部进程。
@pytest.mark.asyncio
async def test_trial_timeout_is_archived_from_control_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = _environment(tmp_path)

    class TimedOutProcess:
        pid = 123
        returncode: int | None = None

        async def communicate(self) -> tuple[bytes, bytes]:
            raise TimeoutError

    process = TimedOutProcess()

    async def create_process(*_args: object, **_kwargs: object) -> TimedOutProcess:
        return process

    async def terminate_process(proc: TimedOutProcess) -> None:
        proc.returncode = -9

    monkeypatch.setattr(direct_subprocess.asyncio, "create_subprocess_exec", create_process)
    monkeypatch.setattr(direct_subprocess, "_terminate_process_tree", terminate_process)
    with pytest.raises(direct_subprocess.WorkerExecutionError) as caught:
        await direct_subprocess.DirectSubprocessAgentAdapter().run(_case(), env)

    assert env.control_dir is not None
    diagnostic_path = env.control_dir / ".eval_execution_diagnostics.jsonl"
    marker_path = env.control_dir / ".eval_worker_exit.json"
    assert diagnostic_path.is_file() and marker_path.is_file()
    assert not (env.workspace / diagnostic_path.name).exists()
    assert not (env.workspace / marker_path.name).exists()

    artifact = tmp_path / "artifact"
    fact = archive_workspace_diagnostics(
        env.workspace,
        artifact,
        caught.value,
        control_dir=env.control_dir,
        session_root=env.control_dir / "sessions",
    )
    archived_marker = json.loads((artifact / "worker_exit.json").read_text(encoding="utf-8"))
    assert fact["execution_outcome"] == "TRIAL_WALL_TIMEOUT"
    assert archived_marker["execution_outcome"] == "TRIAL_WALL_TIMEOUT"
    assert archived_marker["worker_process"]["returncode"] == -9
    assert archived_marker["worker_process"]["termination_requested"] is True
    assert (artifact / "execution_diagnostics.jsonl").is_file()
