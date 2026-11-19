"""覆盖新增选集、固定输出条件与实际发现的pytest夹具错误分类。"""
import argparse
import json
import subprocess
from types import SimpleNamespace

import pytest

from learning import langfuse_eval as native
from learning import real_bugs as bugs
from learning import real_bugs_eval as evaluation


def test_split_selection_rejects_holdout_in_dev():
    """显式开发选择不能意外启动保留任务。"""
    book = {"tasks": [{"id": "one", "split": "dev"}, {"id": "two", "split": "holdout"}]}
    assert [t["id"] for t in evaluation.select_tasks(book, split="dev")] == ["one"]
    with pytest.raises(ValueError, match="outside selected split"):
        evaluation.select_tasks(book, split="dev", task_ids=["two"])


def test_explicit_output_cap_preserves_old_auto_budget(monkeypatch):
    """150trial旧推导为97；显式4096不随次数或预算漂移。"""
    monkeypatch.setattr(native, "MAX_TOOL_ITERATIONS", 40)
    args = argparse.Namespace(max_total_tokens=600000, max_total_cost_usd=1, max_total_seconds=1800)
    assert native._RealBudget(args=args, planned=150).request_output_cap == 97
    assert native._RealBudget(args=args, planned=3).request_output_cap == 4096
    args.max_output_tokens_per_request = 4096
    assert native._RealBudget(args=args, planned=150).request_output_cap == 4096
    args.max_total_tokens = 100000
    assert native._RealBudget(args=args, planned=210).request_output_cap == 4096


def _reported_usage(input_tokens: int, output_tokens: int) -> dict:
    """构造与 SDK reported usage 一致的最小预算记录。"""
    total = input_tokens + output_tokens
    return {"source": "reported", "input_tokens": input_tokens, "output_tokens": output_tokens,
            "total_tokens": total, "reported_tokens": total, "estimated_tokens": 0}


def test_real_budget_stops_independently_at_exact_token_or_cost_limit():
    """输入主导用量耗尽token预算，输出主导用量耗尽费用预算，等于也停止。"""
    token_args = argparse.Namespace(max_total_tokens=100, max_total_cost_usd=1.0,
                                    max_total_seconds=1800, max_output_tokens_per_request=4096)
    token_budget = native._RealBudget(args=token_args, planned=2)
    assert token_budget.record(_reported_usage(99, 0)) is None
    assert token_budget.available() is True
    token_budget.record(_reported_usage(1, 0))
    assert token_budget.used_tokens == 100
    assert token_budget.estimated_cost < token_budget.cost_limit
    assert token_budget.stop_reason == "budget_reached_after_trial"
    assert token_budget.available() is False

    cost_args = argparse.Namespace(max_total_tokens=10000, max_total_cost_usd=0.00012,
                                   max_total_seconds=1800, max_output_tokens_per_request=4096)
    cost_budget = native._RealBudget(args=cost_args, planned=2)
    assert cost_budget.configuration["effective_token_ceiling"] == 10000
    assert cost_budget.configuration["cap_allocation_token_ceiling"] == 100
    cost_budget.record(_reported_usage(0, 100))
    assert cost_budget.used_tokens == 100
    assert cost_budget.estimated_cost == cost_budget.cost_limit
    assert cost_budget.stop_reason == "budget_reached_after_trial"
    assert cost_budget.available() is False


@pytest.mark.parametrize("source,reported,estimated", [
    ("estimated", 0, 5),
    ("mixed", 2, 3),
])
def test_real_budget_still_stops_after_estimated_or_mixed_usage(source, reported, estimated):
    """估算或混合来源照旧累计用量并停止后续trial。"""
    args = argparse.Namespace(max_total_tokens=10000, max_total_cost_usd=1.0, max_total_seconds=1800)
    budget = native._RealBudget(args=args, planned=1)
    usage = {**_reported_usage(5, 0), "source": source,
             "reported_tokens": reported, "estimated_tokens": estimated}
    budget.record(usage)
    assert budget.used_tokens == 5
    assert budget.stop_reason == f"usage_{source}_after_trial"
    assert budget.available() is False


def test_real_budget_still_stops_on_unknown_usage():
    """缺失或无法识别的usage来源仍阻止启动下一trial。"""
    args = argparse.Namespace(max_total_tokens=10000, max_total_cost_usd=1.0, max_total_seconds=1800)
    missing = native._RealBudget(args=args, planned=1)
    missing.record(None)
    assert missing.stop_reason == "usage_unknown_after_trial"
    assert missing.available() is False

    unsupported = native._RealBudget(args=args, planned=1)
    unsupported.record({**_reported_usage(5, 0), "source": "unknown"})
    assert unsupported.stop_reason == "usage_source_unknown_after_trial"
    assert unsupported.available() is False


def test_preview_never_initializes_model_or_credentials(monkeypatch):
    """待授权预览无需任务材料、SDK客户端和平台凭据。"""
    def forbidden(*_args, **_kwargs):
        raise AssertionError("preview accessed runtime")

    monkeypatch.setattr(evaluation.platform, "_keys", forbidden)
    monkeypatch.setattr(native, "_make_nanobot_config", forbidden)
    monkeypatch.setattr(native, "_RealBudget", forbidden)
    monkeypatch.setattr(bugs, "book", lambda: {"revision": "example", "max_output_tokens_per_request": 4096,
                                              "tasks": [{"id": "one", "split": "dev"}]})
    args = argparse.Namespace(split="dev", task=None, n_per_task=3, max_output_tokens_per_request=None,
                              max_total_tokens=None, max_total_cost_usd=None, max_total_seconds=None)
    result = evaluation.preview(args)
    assert result["planned_trials"] == 3
    assert result["max_output_tokens_per_request"] == 4096
    assert result["authorization_granted"] is False
    assert result["pending_authorization_budget"]["max_total_tokens"] is None


def test_preview_budget_matches_runtime_configuration_without_initializing_it(monkeypatch):
    """纯plan与运行共用门槛算法，plan不构造运行预算器或凭据。"""
    def forbidden(*_args, **_kwargs):
        raise AssertionError("preview initialized runtime state")

    monkeypatch.setattr(evaluation.platform, "_keys", forbidden)
    monkeypatch.setattr(native, "_make_nanobot_config", forbidden)
    monkeypatch.setattr(bugs, "book", lambda: {"revision": "example", "tasks": [{"id": "one", "split": "dev"}]})
    args = argparse.Namespace(split="dev", task=None, variant="B", paired_ab=False, n_per_task=1,
                              max_output_tokens_per_request=4096, max_total_tokens=4000000,
                              max_total_cost_usd=2.0, max_total_seconds=7200)
    with monkeypatch.context() as context:
        context.setattr(native, "_RealBudget", forbidden)
        result = evaluation.preview(args)

    runtime = native._RealBudget(args=args, planned=1)
    assert result["budget_configuration"] == runtime.configuration
    assert result["budget_configuration"]["effective_token_ceiling"] == 4000000
    assert result["budget_configuration"]["cap_allocation_token_ceiling"] == 1666666
    assert result["max_output_tokens_per_request"] == 4096
    assert result["authorization_granted"] is False


def test_preview_uses_taskbook_cap_before_default_budget_derivation(monkeypatch):
    """省略CLI cap时，plan与run均优先采用扩展题本默认4096。"""
    tasks = [{"id": f"dev-{index:02d}", "split": "dev"} for index in range(20)]
    monkeypatch.setattr(bugs, "book", lambda: {"revision": "example", "max_output_tokens_per_request": 4096,
                                                "tasks": tasks})
    args = argparse.Namespace(split="dev", task=None, variant="B", paired_ab=False, n_per_task=1,
                              max_output_tokens_per_request=None, max_total_tokens=4000000,
                              max_total_cost_usd=2.0, max_total_seconds=7200)
    forbidden = lambda *_args, **_kwargs: pytest.fail("preview initialized runtime budget")
    with monkeypatch.context() as context:
        context.setattr(native, "_RealBudget", forbidden)
        preview = evaluation.preview(args)

    runtime_args = argparse.Namespace(**vars(args))
    runtime_args.max_output_tokens_per_request = bugs.book()["max_output_tokens_per_request"]
    runtime_budget = native._RealBudget(args=runtime_args, planned=preview["planned_trials"])
    assert preview["planned_trials"] == 20
    assert preview["max_output_tokens_per_request"] == 4096
    assert preview["budget_configuration"] == runtime_budget.configuration
    assert preview["budget_configuration"]["effective_token_ceiling"] == 4000000


def test_setup_error_is_not_bug_reproduction(tmp_path, monkeypatch):
    """实测httpie缺httpbin夹具返回1，必须区别于执行后的断言失败。"""
    task = {"id": "example", "test_file": "tests/test_one.py"}
    checks = tmp_path / "tasks/example/checks/tests"
    checks.mkdir(parents=True)
    (checks / "test_one.py").touch()
    output = SimpleNamespace(returncode=1, stdout="ERROR at setup of test_one\nERROR tests/test_one.py::test_one\n", stderr="")
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: output)
    assert bugs.run_checks(task, tmp_path, tmp_path, targets=["tests/test_one.py"])["status"] == "invalid"
    output.stdout = "FAILED tests/test_one.py::test_one - AssertionError\n1 failed"
    assert bugs.run_checks(task, tmp_path, tmp_path, targets=["tests/test_one.py"])["status"] == "fail"
    # Tornado的真实缺陷会写ERROR级日志；日志级别不是pytest收集/夹具错误。
    output.stdout = "ERROR    tornado.application:web.py:1 callback failed\nFAILED tests/test_one.py::test_one\n1 failed"
    assert bugs.run_checks(task, tmp_path, tmp_path, targets=["tests/test_one.py"])["status"] == "fail"


def test_expanded_regression_does_not_run_target_twice():
    """WebSocket依赖覆盖测试会改模块状态，整文件验收不能先重复执行目标。"""
    task = {"target": "tests/test_ws.py::test_override", "public_targets": ["tests/test_ws.py::test_override"],
            "regression": ["tests/test_ws.py"]}
    assert bugs.task_targets(task, include_regressions=False) == ["tests/test_ws.py::test_override"]
    assert bugs.task_targets(task, include_regressions=True) == ["tests/test_ws.py"]


def test_partial_validation_keeps_unaffected_current_evidence(tmp_path, monkeypatch):
    """新增题本无跨版本reuse文件，重验一题仍必须保留其他已验收项。"""
    tasks = [{"id": name, "target": "tests/test_one.py", "regression": [], "reference_candidate_dir": "reference-candidate"}
             for name in ("one", "two")]
    monkeypatch.setattr(bugs, "book", lambda: {"revision": "expanded", "validation_file": "validation.json", "tasks": tasks})
    previous = {"revision": "expanded", "ready": True, "tasks": [
        {"id": "one", "ready": True}, {"id": "two", "ready": True, "evidence": "unchanged test output"}]}
    (tmp_path / "validation.json").write_text(json.dumps(previous), encoding="utf-8")
    calls = []
    monkeypatch.setattr(bugs, "run_checks", lambda task, *_a, **_k: calls.append(task["id"]) or {"status": "fail"})
    monkeypatch.setattr(bugs, "prepare_reference_candidate", lambda _t, folder: folder / "reference-candidate")
    monkeypatch.setattr(bugs, "grade", lambda *_a: {"status": "valid", "passed": True})
    result = bugs.validate(tmp_path, only_tasks=["one"])
    assert result["ready"] is True
    assert calls == ["one"]
    assert result["reused_tasks"] == ["two"]
    assert result["tasks"][1]["evidence"] == "unchanged test output"


def test_expanded_offline_rejects_holdout_before_credentials(tmp_path, monkeypatch):
    """扩展题的固定答案脚本只允许单开发题，不应意外进入保留集。"""
    book = {"revision": "expanded", "tasks": [{"id": "held", "split": "holdout", "public_targets": ["tests/test_one.py"]}]}
    monkeypatch.setattr(bugs, "book", lambda: book)
    bugs.validation_path(tmp_path).write_text(json.dumps({"revision": "expanded", "ready": True}), encoding="utf-8")
    monkeypatch.setattr(evaluation.platform, "_keys", lambda: pytest.fail("credentials accessed for rejected holdout smoke"))
    args = argparse.Namespace(root=tmp_path, mode="offline", smoke=True, split="holdout", task=["held"])
    with pytest.raises(ValueError, match="exactly one dev task"):
        evaluation.run(args)
