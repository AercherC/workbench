"""限定真实评测的单次尝试、恢复阻断和官方参数合同。"""
import json
from pathlib import Path

import pytest

from learning.memory_control import BudgetedProvider, RunLedger, ControlProvider, BudgetLimitReached
from learning.public_eval import restore_ledger
from nanobot.providers.base import LLMResponse
from nanobot.llm_usage.types import LLMUsage


class OnceProvider(ControlProvider):
    """若误入生产重试入口则失败，暴露评测边界错误。"""
    def __init__(self, fail=False):
        super().__init__()
        self.attempts = 0
        self.fail = fail

    async def chat_stream_with_retry(self, **kwargs):
        raise AssertionError("must bypass retry chain")

    async def chat_stream(self, **kwargs):
        self.attempts += 1
        if self.fail:
            raise TimeoutError("usage unavailable")
        return LLMResponse(content="done", usage=LLMUsage.reported(input_tokens=10, output_tokens=2))


@pytest.mark.asyncio
async def test_single_attempt_failure_survives_restore():
    provider = OnceProvider(fail=True)
    ledger = RunLedger(100000, single_attempt=True)
    wrapped = BudgetedProvider(provider, ledger, [], capture_request_content=False)
    with pytest.raises(TimeoutError):
        await wrapped.chat_stream_with_retry(messages=[])
    provider.fail = False
    with pytest.raises(BudgetLimitReached):
        await wrapped.chat_stream_with_retry(messages=[])
    restored = restore_ledger(ledger.calls, 100000, single_attempt=True)
    with pytest.raises(BudgetLimitReached):
        restored.before_call()
    assert provider.attempts == 1 and restored.unknown_usage_calls == 1
    assert restored.calls[0]["usage"] is None


@pytest.mark.asyncio
async def test_single_attempt_success_and_preflight():
    provider = OnceProvider()
    ledger = RunLedger(100000, single_attempt=True)
    wrapped = BudgetedProvider(provider, ledger, [], capture_request_content=False)
    await wrapped.chat_stream_with_retry(messages=[])
    assert provider.attempts == 1 and ledger.known_total_tokens == 12
    ledger.max_total_tokens = 13
    with pytest.raises(BudgetLimitReached):
        await wrapped.chat_stream_with_retry(messages=[])
    assert provider.attempts == 1


@pytest.mark.asyncio
async def test_error_response_is_unknown_not_estimated_success():
    """兼容Provider返回错误响应时不能估算成已知用量后继续。"""
    class ErrorResponse(OnceProvider):
        async def chat_stream(self, **kwargs):
            self.attempts += 1
            return LLMResponse(content="timeout", finish_reason="error")
    provider = ErrorResponse()
    ledger = RunLedger(100000, single_attempt=True)
    wrapped = BudgetedProvider(provider, ledger, [], capture_request_content=False)
    await wrapped.chat_stream_with_retry(messages=[])
    with pytest.raises(BudgetLimitReached):
        await wrapped.chat_stream_with_retry(messages=[])
    assert provider.attempts == 1 and ledger.unknown_usage_calls == 1


def test_execution_denominator_preserves_non_success():
    from learning.public_eval import execution_summary
    assert execution_summary([])["success_rate"] is None
    summary = execution_summary(["success", "failure", "denied", "cancelled", "unknown"])
    assert summary["denominator"] == 5 and summary["success_rate"] == 0.2


def test_official_checker_optional_parameters():
    """直接使用已固定 checker；可选默认参数可省略，错值仍拒绝。"""
    from learning.public_compare import official_ast
    root = Path("D:/code/nanobot-runs/public-comparison-20261103")
    if not (root / "cases.json").exists():
        pytest.skip("external fixed BFCL fixture not prepared")
    # 使用合成参数合同，留出题答案不参与适配开发。
    case = {"id": "simple_python_fixture", "functions": [{"name": "demo.area", "parameters": {
        "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}, "z": {"type": "integer"}},
        "required": ["x", "y"]}}]}
    ref = {"ground_truth": [{"demo.area": {"x": [2], "y": [3], "z": [0, ""]}}]}
    for args, expected in [({"x": 2, "y": 3}, True), ({"x": 2, "y": 3, "z": 0}, True), ({"x": 2, "y": 6}, False)]:
        assert official_ast(root, case, [{"name": "demo_area", "arguments": args}], ref)["valid"] is expected



def test_score_binding_and_paired_coverage(tmp_path):
    """未运行/未标注不补零，跨版本与记忆对照使用各自完整配对。"""
    from learning.public_compare import score
    from learning.public_eval import write_json
    write_json(tmp_path / "cases.json", [{"id": "q", "condition": "cross-session"}])
    write_json(tmp_path / "grading-only.json", {"tools": []})
    labels = []
    for group, ok in [("A0", False), ("A1", True)]:
        row = {"case": "q", "group": "A", "run_id": group, "answer": group,
               "usage": {"total": {"calls": 1}}}
        directory = tmp_path / "runs" / (group + "-q")
        directory.mkdir(parents=True)
        write_json(directory / "result.json", row)
        labels.append({**row, "comparison_group": group, "correct": ok, "basis": "synthetic contract"})
    write_json(tmp_path / "annotations.json", labels)
    score(tmp_path, tmp_path / "annotations.json")
    metrics = json.loads((tmp_path / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["N_plan"] == 14 and metrics["N_completed"] == 2
    assert metrics["pairs"]["memory:A0->A1"]["improved"] == 1
    assert metrics["pairs"]["memory:A1->B1"]["denominator"] == 0
    labels[0]["answer"] = "another answer"
    write_json(tmp_path / "annotations.json", labels)
    with pytest.raises(ValueError):
        score(tmp_path, tmp_path / "annotations.json")

class ResponseSequence(ControlProvider):
    """固定响应经真实 Agent 路径复现边界，不调用模型。"""
    def __init__(self, responses):
        super().__init__()
        self.responses = iter(responses)
        self.attempts = 0

    async def chat_stream(self, **kwargs):
        self.attempts += 1
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        if response.finish_reason != "error":
            response.usage = LLMUsage.reported(input_tokens=10, output_tokens=2)
        return response


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario,expected,completed,answered", [
    ("repeat", True, True, True), ("recover", False, True, True),
    ("same_response", False, True, True), ("empty", False, True, True),
    ("later_error", True, False, False), ("first_error", None, False, False),
    ("exception", None, False, False), ("max_iterations", True, False, True),
])
async def test_first_response_through_agent(tmp_path, scenario, expected, completed, answered):
    """首次整组决定 AST；后续恢复、重复或失败只改变轨迹和运行终态。"""
    from learning.public_compare import score
    from learning.public_eval import run_case, write_json
    from nanobot.providers.base import ToolCallRequest
    import shutil
    fixture = Path("D:/code/nanobot-runs/public-comparison-20261103/third-party")
    if not fixture.exists():
        pytest.skip("external fixed BFCL checker fixture not prepared")
    shutil.copytree(fixture / "bfcl_eval/eval_checker/ast_eval", tmp_path / "third-party/bfcl_eval/eval_checker/ast_eval")
    case = {"id": "simple_python_synthetic", "condition": "bfcl", "question": "Use demo.area x=2",
            "functions": [{"name": "demo.area", "description": "Synthetic area", "parameters": {
                "type": "dict", "properties": {"x": {"type": "integer"}}, "required": ["x"]}}]}
    def call(x=2, count=1):
        return LLMResponse(content=None, tool_calls=[ToolCallRequest(str(i), "demo_area", {"x": x}) for i in range(count)])
    done = LLMResponse(content="Synthetic answer")
    error = LLMResponse(content="Synthetic transport timeout", finish_reason="error")
    sequences = {"repeat": [call(), call(), done], "recover": [call(3), call(), done],
                 "same_response": [call(count=2), done], "empty": [done],
                 "later_error": [call(), error], "first_error": [error],
                 "exception": [TimeoutError("synthetic")], "max_iterations": [call(), call(), call(), call(), done]}
    provider = ResponseSequence(sequences[scenario])
    row = await run_case(case, "A", tmp_path / "runs/A0-synthetic", provider=provider,
                         ledger=RunLedger(1000000, single_attempt=True))
    write_json(tmp_path / "cases.json", [case])
    write_json(tmp_path / "grading-only.json", {"tools": [{"id": case["id"], "ground_truth": [{"demo.area": {"x": [2]}}]}]})
    write_json(tmp_path / "annotations.json", [])
    score(tmp_path, tmp_path / "annotations.json")
    scored = json.loads((tmp_path / "scored-results.json").read_text(encoding="utf-8"))[0]
    assert scored.get("verdict") is expected
    assert scored["completed"] is completed and scored["answered"] is answered
    if scenario in {"first_error", "exception"}:
        assert provider.attempts == 1 and row["usage"]["total"]["unknown_usage_calls"] == 1
    if scenario == "max_iterations":
        assert row["stop_reason"] == "max_iterations" and row["answer"] == "Synthetic answer"
        from learning.public_eval import score_answers
        label = {**row, "correct": True, "basis": "synthetic core answer"}
        assert score_answers([row], [label])["groups"]["A"]["correct"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,correct", [("normal", True), ("error", None), ("exception", None), ("budget", None)])
async def test_irrelevance_failure_not_answer(tmp_path, kind, correct):
    """正常零调用可评分；基础设施失败或请求前拒绝均保持 N/A。"""
    from learning.public_eval import run_case, write_json, score_answers
    from learning.public_compare import score
    case = {"id": "irrelevance_synthetic", "condition": "bfcl", "functions": [], "question": "No applicable function"}
    response = {"normal": LLMResponse(content="No applicable tool"),
                "error": LLMResponse(content="Synthetic transport timeout", finish_reason="error"),
                "exception": TimeoutError("synthetic"), "budget": LLMResponse(content="unused")}[kind]
    provider = ResponseSequence([response])
    row = await run_case(case, "A", tmp_path / "runs/A0-synthetic", provider=provider,
                         ledger=RunLedger(1 if kind == "budget" else 100000, single_attempt=True))
    write_json(tmp_path / "cases.json", [case])
    write_json(tmp_path / "grading-only.json", {"tools": []})
    write_json(tmp_path / "annotations.json", [])
    score(tmp_path, tmp_path / "annotations.json")
    metrics = json.loads((tmp_path / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["groups"]["tools:A0"]["correct"] == (1 if correct else None)
    assert metrics["N_completed"] == metrics["N_judged"] == metrics["N_answered"] == int(kind == "normal")
    if kind != "normal":
        assert row["answer"] is None
        assert score_answers([row], [{**row, "correct": True, "basis": "invalid error label"}])["groups"] == {}
    assert provider.attempts == (0 if kind == "budget" else 1)


def test_legacy_flat_calls_unscorable(tmp_path):
    """旧 BFCL 扁平调用缺响应边界，不能猜成首轮或通过 irrelevance。"""
    from learning.public_compare import score
    from learning.public_eval import write_json
    write_json(tmp_path / "cases.json", [{"id": "irrelevance_legacy", "condition": "bfcl"}])
    write_json(tmp_path / "grading-only.json", {"tools": []})
    directory = tmp_path / "runs/A0-legacy"
    directory.mkdir(parents=True)
    write_json(directory / "result.json", {"case": "irrelevance_legacy", "group": "A", "run_id": "legacy",
        "answer": "No tool", "stop_reason": "completed", "tool_calls": [], "usage": {"total": {"calls": 1}}})
    write_json(tmp_path / "annotations.json", [])
    score(tmp_path, tmp_path / "annotations.json", tmp_path / "offline")
    metrics = json.loads((tmp_path / "offline/metrics.json").read_text(encoding="utf-8"))
    assert metrics["N_completed"] == 1 and metrics["N_judged"] == 0
    assert not (tmp_path / "metrics.json").exists()
