"""只覆盖新题本适配的分母、改动边界、候选超时和收费入口门槛。"""
import asyncio
import argparse
import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from learning import real_bugs as bugs
from learning import real_bugs_eval as evaluation


@pytest.fixture(autouse=True)
def isolated_lifecycle_unit_tests(monkeypatch):
    """本文件的 SDK 均为时钟/归因替身；真实容器接入另由专用集成测试覆盖。"""
    class Environment:
        def __init__(self, *_args):
            self.evidence = {'version': 'unit-test-only'}

        async def start(self):
            pass

    monkeypatch.setattr(evaluation, 'TaskEnvironment', Environment)


def test_dispatch_deduplication_and_missing_terminal():
    """SDK 重复送达不能重复计数，取消后缺终态仍须进入分派分母。"""
    start = {"type": "tool.started", "iteration": 0, "tool_call_id": "read"}
    end = {**start, "type": "tool.completed"}
    pending = {"type": "tool.started", "iteration": 1, "tool_call_id": "read"}
    result = evaluation.tool_metrics([start, start, end, end, pending], "one-run")
    assert result == {"dispatched": 2, "success": 1, "failed": 0, "unknown": 1,
                      "success_rate": 0.5, "interpretation": "lower_bound_incomplete"}
    assert evaluation.tool_metrics([], "empty")["success_rate"] is None


def test_multi_module_fix_and_candidate_timeout(tmp_path, monkeypatch):
    """真实上游题允许跨实现模块修复；已复现环境中的候选卡死是有效失败。"""
    task = bugs.book()["tasks"][0]
    source = bugs.ROOT / "tasks" / task["id"]
    candidate = tmp_path / "candidate"
    shutil.copytree(source / "buggy", candidate)
    shutil.copyfile(source / "reference/tqdm/contrib/__init__.py", candidate / "tqdm/contrib/__init__.py")
    extra = candidate / "tqdm/__init__.py"
    extra.write_bytes(extra.read_bytes() + b"\n")
    assert bugs.boundary(task, candidate, source / "buggy") == []
    assert bugs.grade(task, candidate, bugs.ROOT)["passed"] is True
    # 在允许修改的模块阻塞导入，测试限时由 grader 拥有；不改变共享镜像或冻结初态。
    module = candidate / "tqdm/contrib/__init__.py"
    module.write_text("import time; time.sleep(20)\n" + module.read_text(encoding="utf-8"), encoding="utf-8")
    settings = bugs.book()
    monkeypatch.setattr(bugs, "book", lambda: {**settings, "test_timeout_seconds": 3})
    result = bugs.grade(task, candidate, bugs.ROOT)
    assert result["status"] == "valid"
    assert result["passed"] is False
    assert result["reason"] == "timeout"
    monkeypatch.setattr(bugs, "book", lambda: settings)
    module.write_text("def broken(:\n", encoding="utf-8")
    result = bugs.grade(task, candidate, bugs.ROOT)
    assert result["status"] == "valid"
    assert result["passed"] is False
    assert result["reason"] == "candidate_test_collection"


def test_real_requires_authorization_and_complete_budget(tmp_path, monkeypatch):
    """缺授权或预算时，在读取平台凭据、构建模型客户端前拒绝真实模式。"""
    bugs.validation_path(tmp_path).write_text(json.dumps({"ready": True, "revision": bugs.book()["revision"]}))

    def unexpected_keys():
        raise AssertionError("credential access before real authorization")

    monkeypatch.setattr(evaluation.platform, "_keys", unexpected_keys)
    for authorize, count, tokens, cost, seconds in [(False, 1, 100, 1, 60), (True, 1, 100, None, 60)]:
        args = argparse.Namespace(root=tmp_path, mode="real", authorize_real=authorize,
                                  n_per_task=count, max_total_tokens=tokens,
                                  max_total_cost_usd=cost, max_total_seconds=seconds)
        with pytest.raises(ValueError, match="explicit authorization"):
            evaluation.run(args)


def test_summary_keeps_attempted_errors_separate_from_budget_skips():
    """已启动异常计入 invalid，只有带预算原因的条目计入 not_started。"""
    attempts = [
        {"trial_validity": "valid", "grade_outcome": "pass"},
        {"trial_validity": "valid", "grade_outcome": "fail"},
        {"trial_validity": "harness_invalid", "grade_outcome": "invalid", "usage": None},
        {"trial_validity": "harness_invalid", "grade_outcome": "invalid", "usage": None},
    ]
    skipped = [{"trial_id": "05-budget", "run_outcome": "not_started",
                "reason": "token_or_cost_budget_exhausted"}]

    counts = evaluation.summary(attempts, 5, skipped)

    assert counts == {"N_plan": 5, "N_attempt": 4, "N_valid": 2, "N_invalid": 2,
                      "N_pass": 1, "not_started": 1,
                      "not_started_by_reason": {"token_or_cost_budget_exhausted": 1},
                      "unaccounted": 0, "unfinished_or_unknown": 0, "acceptance_rate": 0.5}


def test_batch_reconciliation_rejects_sdk_omissions_and_accepts_explicit_skips():
    """官方 SDK 漏掉已启动项时不能通过；显式预算跳过可单独对账。"""
    attempts = [{"trial_id": "01-started", "trial_validity": "harness_invalid", "grade_outcome": "invalid"}]
    skipped = [{"trial_id": "02-budget", "run_outcome": "not_started", "reason": "time_budget_exhausted"}]
    sdk_results = [SimpleNamespace(output={"trial_id": trial_id})
                   for trial_id in ("01-started", "02-budget")]

    complete = evaluation.reconcile_batch(["01-started", "02-budget"], attempts, skipped,
                                          sdk_results, budgeted=True)
    missing = evaluation.reconcile_batch(["01-started", "02-budget"], attempts, skipped,
                                         sdk_results[:1], budgeted=True)

    assert complete["passed"] is True
    assert complete["not_started"] == 1
    assert missing["passed"] is False
    assert missing["errors"]["missing_sdk"] == ["02-budget"]


def test_docker_start_error_is_not_a_candidate_test_failure(tmp_path, monkeypatch):
    """Docker daemon 返回码 1 且没有 pytest 输出时属于 grader 环境无效。"""
    task = bugs.book()["tasks"][0]
    checks = tmp_path / "tasks" / task["id"] / task["checks_dir"] / task["test_file"]
    checks.parent.mkdir(parents=True)
    checks.write_text("", encoding="utf-8")

    def fake_run(command, **_kwargs):
        if "run" in command:
            return SimpleNamespace(returncode=1, stdout="", stderr="Docker Engine is unavailable")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(bugs.subprocess, "run", fake_run)
    result = bugs.run_checks(task, tmp_path, tmp_path, targets=[task["target"]])

    assert result["status"] == "invalid"
    assert result["reason"] == "test_runner_not_started"


def test_trial_timer_excludes_preparation_and_includes_agent_cleanup_and_grader(tmp_path, monkeypatch):
    """准备时长不进入主耗时，Agent 收尾和独立评分仍计入端到端耗时。"""
    task = bugs.book()["tasks"][0]

    class ScriptedServer:
        """替代网络 fixture，只为定时测试提供可用的 loopback 地址。"""

        def __init__(self, _steps):
            self.base_url = "http://127.0.0.1:1/v1"
            self.server = SimpleNamespace(requests=[])

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

    def run_timed_trial(name, *, preparation, agent, cleanup, grading):
        clock = {"now": 0.0}
        monkeypatch.setattr(evaluation, "time", SimpleNamespace(monotonic=lambda: clock["now"]))

        def copy_workspace(_source, destination):
            clock["now"] += preparation
            Path(destination).mkdir(parents=True)

        def write_config(**_kwargs):
            clock["now"] += 1.0

        async def run_agent(**_kwargs):
            clock["now"] += agent + cleanup
            return {"stop_reason": "completed", "error": None, "stream_exception_type": None,
                    "cleanup_errors": [], "events": [], "usage": None, "root_context": {}}

        def grade(*_args, **_kwargs):
            clock["now"] += grading
            return {"status": "valid", "passed": False, "reason": "fail"}

        monkeypatch.setattr(evaluation.shutil, "copytree", copy_workspace)
        monkeypatch.setattr(evaluation.native, "_make_nanobot_config", write_config)
        monkeypatch.setattr(evaluation.native, "_run_nanobot_trial", run_agent)
        monkeypatch.setattr(evaluation.native, "_ScriptedChatServer", ScriptedServer)
        monkeypatch.setattr(evaluation.bugs, "grade", grade)
        monkeypatch.setattr(evaluation, "patch", lambda *_args: "")
        monkeypatch.setattr(evaluation.bugs, "save", lambda *_args: None)
        output = tmp_path / name
        output.mkdir()
        return asyncio.run(evaluation.trial(task=task, case="scripted_repair", trial_id=name,
            client=object(), output=output, root=tmp_path / "frozen", budget=None,
            lifecycle={"started_at": clock["now"], "state": {}}))

    baseline = run_timed_trial("baseline", preparation=5, agent=2, cleanup=1, grading=4)
    slower_preparation = run_timed_trial("slower-preparation", preparation=40, agent=2, cleanup=1, grading=4)
    slower_agent_cleanup = run_timed_trial("slower-agent-cleanup", preparation=40, agent=3, cleanup=1, grading=4)
    slower_grader = run_timed_trial("slower-grader", preparation=40, agent=2, cleanup=1, grading=6)

    assert baseline["duration_seconds"] == 7
    assert slower_preparation["duration_seconds"] == baseline["duration_seconds"]
    assert slower_agent_cleanup["duration_seconds"] == baseline["duration_seconds"] + 1
    assert slower_grader["duration_seconds"] == baseline["duration_seconds"] + 2


def test_preparation_failure_is_counted_with_na_duration(tmp_path, monkeypatch):
    """工作区未准备好时保留已启动 invalid，但不伪造执行耗时。"""
    task = bugs.book()["tasks"][0]
    clock = {"now": 100.0}
    monkeypatch.setattr(evaluation, "time", SimpleNamespace(monotonic=lambda: clock["now"]))

    def fail_copy(_source, _destination):
        clock["now"] += 5
        raise OSError("workspace copy failed")

    monkeypatch.setattr(evaluation.shutil, "copytree", fail_copy)
    monkeypatch.setattr(evaluation.bugs, "save", lambda *_args: None)
    output = tmp_path / "preparation-failure"
    output.mkdir()
    result = {"items": [], "not_started": [], "counts": {}, "real_counts": {},
              "real_tokens": None, "real_cost_usd": None, "mode": "offline",
              "revision": bugs.book()["revision"], "evaluation_contract": evaluation.EVALUATION_CONTRACT}
    item = {"metadata": {"trial_id": "01-preparation-failure", "task_id": task["id"]},
            "input": {"case": "scripted_repair"}}

    value = asyncio.run(evaluation.run_item(item=item, tasks=[task], client=object(), output=output,
        root=tmp_path / "frozen", budget=None, result=result, planned=1))
    evaluation.write_report(result, output)

    assert value["run_outcome"] == "harness_invalid"
    assert value["trial_validity"] == "harness_invalid"
    assert value["failure_phase"] == "workspace_preparation"
    assert value["duration_seconds"] is None
    assert result["counts"]["N_attempt"] == 1
    report = (output / "REPORT.md").read_text(encoding="utf-8")
    assert "| 01-preparation-failure / tqdm-1 | A | harness_invalid | invalid | 0/0 (0/0) | N/A | N/A | None | N/A/N/A (unknown) synthetic | N/A |" in report


@pytest.mark.parametrize('failure', ['provider', 'environment', 'command_timeout', 'command_cleanup'])
def test_sdk_provider_error_stays_invalid_with_original_error(tmp_path, monkeypatch, failure):
    """provider 或执行后端故障不能被 completed/已有补丁掩盖为成功。"""
    task = bugs.book()["tasks"][0]

    class ScriptedServer:
        def __init__(self, _steps):
            self.base_url = "http://127.0.0.1:1/v1"
            self.server = SimpleNamespace(requests=[])

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

    monkeypatch.setattr(evaluation.shutil, "copytree", lambda _source, destination: Path(destination).mkdir(parents=True))
    monkeypatch.setattr(evaluation.native, "_make_nanobot_config", lambda **_kwargs: None)
    monkeypatch.setattr(evaluation.native, "_ScriptedChatServer", ScriptedServer)

    async def provider_error(**_kwargs):
        if failure == 'environment':
            _kwargs['task_environment'].evidence['failure'] = 'RuntimeError'
        if failure.startswith('command_'):
            _kwargs['task_environment'].evidence.update(termination_reason='command_time_limit',
                command_started=True, cleanup_confirmed=failure == 'command_timeout')
            if failure == 'command_cleanup':
                _kwargs['task_environment'].evidence['cleanup_error'] = 'RuntimeError'
        return {"stop_reason": "error" if failure == 'provider' else 'completed', "error": "provider rejected request", "stream_exception_type": None,
                "cleanup_errors": [], "events": [], "usage": None, "root_context": {}}

    def unexpected_grade(*_args, **_kwargs):
        raise AssertionError("provider failure must not be reclassified by candidate grading")

    monkeypatch.setattr(evaluation.native, "_run_nanobot_trial", provider_error)
    monkeypatch.setattr(evaluation.bugs, "grade", unexpected_grade)
    monkeypatch.setattr(evaluation, "patch", lambda *_args: "")
    monkeypatch.setattr(evaluation.bugs, "save", lambda *_args: None)
    output = tmp_path / "provider-error"
    output.mkdir()

    value = asyncio.run(evaluation.trial(task=task, case="scripted_repair", trial_id="provider-error",
        client=object(), output=output, root=tmp_path / "frozen", budget=None,
        lifecycle={"started_at": 0.0, "state": {}}))

    assert value["run_outcome"] == "runtime_error"
    assert value["trial_validity"] == ('valid' if failure == 'command_timeout' else 'harness_invalid')
    reasons = {'provider': 'agent_execution_error', 'environment': 'execution_environment_error',
               'command_timeout': 'command_time_limit', 'command_cleanup': 'agent_cleanup_failed'}
    assert value["grader"]["reason"] == reasons[failure]
    if failure == 'command_timeout':
        assert value['grade_outcome'] == 'fail' and value['grader']['tests'] == 'not_run'
        assert evaluation.summary([value], 1, [])['N_valid'] == 1
    assert value["sdk"]["error"] == "provider rejected request"


def test_agent_budget_timeout_is_not_reported_as_completed(tmp_path, monkeypatch):
    """已启动 Agent 的时间预算超限保留有效失败，运行状态不写 completed。"""
    task = bugs.book()["tasks"][0]
    monkeypatch.setattr(evaluation.native, "_make_nanobot_config", lambda **_kwargs: None)
    monkeypatch.setattr(evaluation, "patch", lambda *_args: "")
    monkeypatch.setattr(evaluation.bugs, "save", lambda *_args: None)
    monkeypatch.setattr(evaluation.shutil, "copytree", lambda _source, destination: Path(destination).mkdir(parents=True))

    async def timeout_agent(**_kwargs):
        raise TimeoutError

    def unexpected_grade(*_args, **_kwargs):
        raise AssertionError("agent time limit keeps its existing valid-fail contract")

    monkeypatch.setattr(evaluation.native, "_run_nanobot_trial", timeout_agent)
    monkeypatch.setattr(evaluation.bugs, "grade", unexpected_grade)
    output = tmp_path / "budget-timeout"
    output.mkdir()
    budget = SimpleNamespace(deadline=evaluation.time.monotonic() + 30, request_output_cap=100)

    value = asyncio.run(evaluation.trial(task=task, case="real", trial_id="budget-timeout",
        client=object(), output=output, root=tmp_path / "frozen", budget=budget,
        lifecycle={"started_at": evaluation.time.monotonic(), "state": {}}))

    assert value["run_outcome"] == "budget_exceeded"
    assert value["trial_validity"] == "valid"
    assert value["grade_outcome"] == "fail"
    assert value["grader"]["reason"] == "trial_time_limit"


def test_invalid_grader_records_phase_without_rewriting_agent_outcome(tmp_path, monkeypatch):
    """评分材料故障保留 grading 阶段和 invalid，不覆盖 Agent 的完成状态。"""
    task = bugs.book()["tasks"][0]

    class ScriptedServer:
        def __init__(self, _steps):
            self.base_url = "http://127.0.0.1:1/v1"
            self.server = SimpleNamespace(requests=[])

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

    monkeypatch.setattr(evaluation.shutil, "copytree", lambda _source, destination: Path(destination).mkdir(parents=True))
    monkeypatch.setattr(evaluation.native, "_make_nanobot_config", lambda **_kwargs: None)
    monkeypatch.setattr(evaluation.native, "_ScriptedChatServer", ScriptedServer)
    async def completed_agent(**_kwargs):
        return {"stop_reason": "completed", "error": None, "stream_exception_type": None,
                "cleanup_errors": [], "events": [], "usage": None, "root_context": {}}

    monkeypatch.setattr(evaluation.native, "_run_nanobot_trial", completed_agent)
    monkeypatch.setattr(evaluation.bugs, "grade", lambda *_args, **_kwargs:
        {"status": "invalid", "reason": "task_tree_missing"})
    monkeypatch.setattr(evaluation, "patch", lambda *_args: "")
    monkeypatch.setattr(evaluation.bugs, "save", lambda *_args: None)
    output = tmp_path / "invalid-grader"
    output.mkdir()

    value = asyncio.run(evaluation.trial(task=task, case="scripted_repair", trial_id="invalid-grader",
        client=object(), output=output, root=tmp_path / "frozen", budget=None,
        lifecycle={"started_at": 0.0, "state": {}}))

    assert value["run_outcome"] == "completed"
    assert value["trial_validity"] == "harness_invalid"
    assert value["grade_outcome"] == "invalid"
    assert value["failure_phase"] == "grading"
    assert value["grader"]["reason"] == "task_tree_missing"
