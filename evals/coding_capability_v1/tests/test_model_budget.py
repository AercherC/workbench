"""验证评测模型额度在离线 Provider 边界上的执行语义。"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from evals.coding_capability_v1 import runner as capability_runner
from evals.coding_capability_v1.loader import discover_hc_v2_test_cases
from evals.kama_eval.agent.base import AgentAdapter
from evals.kama_eval.environment.base import TrialEnvironment
from evals.kama_eval.execution_diagnostics import (
    DiagnosticProvider,
    EvaluationBudgetExceeded,
    ExecutionDiagnostics,
    ProviderAttemptTimeout,
    infer_execution_fact,
    summarize_diagnostics,
)
from evals.kama_eval.schema import AgentRunArtifact, EvalCase
from kama_claude.core.bus.events import LlmUsageEvent
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, UsageStats


class ScriptedProvider:
    """用预设响应驱动 provider wrapper，不访问网络或模型 API。"""

    # 保存离线响应并记录真正进入 provider 的请求数。
    def __init__(
        self,
        responses: list[LlmResponse | BaseException],
        *,
        delay_seconds: float = 0.0,
    ) -> None:
        self.responses = list(responses)
        self.delay_seconds = delay_seconds
        self.calls = 0

    # 返回预设响应并发布同真实 Provider 一致的安全用量事件。
    async def chat(
        self,
        messages: list[dict[str, object]],
        tool_schemas: list[dict[str, object]],
        bus: EventBus,
        run_id: str,
        *,
        step: int = 0,
        system: str | None = None,
    ) -> LlmResponse:
        del messages, tool_schemas, step, system
        self.calls += 1
        if self.delay_seconds:
            await asyncio.sleep(self.delay_seconds)
        result = self.responses.pop(0)
        if isinstance(result, BaseException):
            raise result
        if result.usage is not None:
            await bus.publish(
                LlmUsageEvent(
                    run_id=run_id,
                    input_tokens=result.usage.input_tokens,
                    output_tokens=result.usage.output_tokens,
                    cache_read_input_tokens=result.usage.cache_read_input_tokens,
                    cache_creation_input_tokens=result.usage.cache_creation_input_tokens,
                    ts="2026-09-27T00:00:00+00:00",
                )
            )
        return result


# 构造带离线 Provider 与诊断文件的额度测试夹具。
async def _provider_fixture(
    tmp_path: Any,
    responses: list[LlmResponse | BaseException],
    **limits: Any,
) -> tuple[ExecutionDiagnostics, EventBus, DiagnosticProvider, ScriptedProvider]:
    diagnostics = ExecutionDiagnostics(
        tmp_path / "execution_diagnostics.jsonl", heartbeat_interval_seconds=60
    )
    await diagnostics.start()
    bus = EventBus()
    diagnostics.subscribe(bus)
    inner = ScriptedProvider(responses)
    provider = DiagnosticProvider(inner, diagnostics, **limits)
    return diagnostics, bus, provider, inner


# 以指定 step 发出模型请求，便于离线测试额度边界。
async def _chat(provider: DiagnosticProvider, bus: EventBus, step: int) -> LlmResponse:
    return await provider.chat([], [], bus, "offline-run", step=step)


# 构造不依赖真实 API 的完整 token 用量响应。
def _response(
    *, input_tokens: int, output_tokens: int, cache_read: int = 0, cache_create: int = 0
) -> LlmResponse:
    return LlmResponse(
        stop_reason="end_turn",
        usage=UsageStats(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_read_input_tokens=cache_read,
            cache_creation_input_tokens=cache_create,
        ),
    )


# 功能：验证完成响应数到达单题上限后在下一次 API 请求前拦截。
# 设计：两个完整响应都允许返回，第三次 chat 不进入离线 Provider，并单独归类为评测额度停止。
@pytest.mark.asyncio
async def test_model_response_limit_blocks_before_next_request(tmp_path: Any) -> None:
    diagnostics, bus, provider, inner = await _provider_fixture(
        tmp_path,
        [_response(input_tokens=2, output_tokens=1) for _ in range(3)],
        max_model_responses=2,
        max_tokens_including_cache=100,
    )
    await _chat(provider, bus, 1)
    await _chat(provider, bus, 2)
    with pytest.raises(EvaluationBudgetExceeded, match="MODEL_CALL_LIMIT"):
        await _chat(provider, bus, 3)
    await diagnostics.stop(outcome="MODEL_CALL_LIMIT", root_cause="EVALUATION")

    summary = summarize_diagnostics(diagnostics.path)
    assert inner.calls == 2
    assert summary["evaluation_limit"]["outcome"] == "MODEL_CALL_LIMIT"
    assert summary["evaluation_limit"]["completed_model_responses"] == 2
    fact = infer_execution_fact(
        agent_status="failed", agent_reason="llm_error", diagnostics=summary
    )
    assert fact == {
        "execution_outcome": "MODEL_CALL_LIMIT",
        "root_cause": "EVALUATION",
        "score_status": "NOT_SCORED",
    }


# 功能：验证 token 上限计入 cache read/create 且准确到界后拒绝下一次请求。
# 设计：前两次响应合计正好十 token，边界值可被使用，只有第三次请求会触发独立额度结果。
@pytest.mark.asyncio
async def test_token_limit_counts_cache_and_blocks_at_exact_boundary(tmp_path: Any) -> None:
    diagnostics, bus, provider, inner = await _provider_fixture(
        tmp_path,
        [
            _response(input_tokens=2, output_tokens=2, cache_read=2),
            _response(input_tokens=1, output_tokens=1, cache_create=2),
            _response(input_tokens=1, output_tokens=1),
        ],
        max_model_responses=10,
        max_tokens_including_cache=10,
    )
    await _chat(provider, bus, 1)
    await _chat(provider, bus, 2)
    with pytest.raises(EvaluationBudgetExceeded, match="TOKEN_LIMIT"):
        await _chat(provider, bus, 3)
    await diagnostics.stop(outcome="TOKEN_LIMIT", root_cause="EVALUATION")

    summary = summarize_diagnostics(diagnostics.path)
    assert inner.calls == 2
    assert summary["token_usage"]["input_tokens"] == 3
    assert summary["token_usage"]["output_tokens"] == 3
    assert summary["token_usage"]["cache_read_tokens"] == 2
    assert summary["token_usage"]["cache_creation_tokens"] == 2
    assert summary["evaluation_limit"]["cumulative_tokens_including_cache"] == 10


# 功能：验证超限的单个在途响应允许完成，但其实际超额消耗触发评测限额。
# 设计：第二次响应将累计量从七推至十二，Provider 调用只发生两次且结果标为 EVALUATION。
@pytest.mark.asyncio
async def test_single_in_flight_response_can_exceed_token_limit(tmp_path: Any) -> None:
    diagnostics, bus, provider, inner = await _provider_fixture(
        tmp_path,
        [
            _response(input_tokens=5, output_tokens=2),
            _response(input_tokens=4, output_tokens=1),
        ],
        max_model_responses=10,
        max_tokens_including_cache=10,
    )
    await _chat(provider, bus, 1)
    with pytest.raises(EvaluationBudgetExceeded, match="TOKEN_LIMIT"):
        await _chat(provider, bus, 2)
    await diagnostics.stop(outcome="TOKEN_LIMIT", root_cause="EVALUATION")

    summary = summarize_diagnostics(diagnostics.path)
    assert inner.calls == 2
    assert summary["evaluation_limit"]["cumulative_tokens_including_cache"] == 12
    assert summary["token_usage"]["token_usage_complete"] is True


# 功能：验证额度启用后用量缺失会阻止继续推理并标记不完整。
# 设计：一条无 usage 的完成响应立刻产生 TOKEN_USAGE_UNAVAILABLE，后续模型调用不会进入 Provider。
@pytest.mark.asyncio
async def test_missing_usage_stops_token_limited_evaluation(tmp_path: Any) -> None:
    diagnostics, bus, provider, inner = await _provider_fixture(
        tmp_path,
        [LlmResponse(stop_reason="end_turn"), _response(input_tokens=1, output_tokens=1)],
        max_model_responses=10,
        max_tokens_including_cache=100,
    )
    with pytest.raises(EvaluationBudgetExceeded, match="TOKEN_USAGE_UNAVAILABLE"):
        await _chat(provider, bus, 1)
    await diagnostics.stop(outcome="TOKEN_USAGE_UNAVAILABLE", root_cause="EVALUATION")

    summary = summarize_diagnostics(diagnostics.path)
    assert inner.calls == 1
    assert summary["evaluation_limit"]["completed_model_responses"] == 1
    assert summary["evaluation_limit"]["outcome"] == "TOKEN_USAGE_UNAVAILABLE"
    assert summary["token_usage"]["token_usage_complete"] is False


# 功能：验证 provider attempt 超时不计为完成响应，也不会伪装成额度停止。
# 设计：用可取消的本地延时 Provider 触发显式 attempt 截止，并核对 timeout 根因仍为 Provider。
@pytest.mark.asyncio
async def test_provider_timeout_is_not_counted_as_a_completed_response(tmp_path: Any) -> None:
    diagnostics, bus, provider, inner = await _provider_fixture(
        tmp_path,
        [_response(input_tokens=1, output_tokens=1)],
        attempt_timeout_seconds=0.001,
        max_model_responses=1,
        max_tokens_including_cache=100,
    )
    inner.delay_seconds = 0.02
    with pytest.raises(ProviderAttemptTimeout):
        await _chat(provider, bus, 1)
    await diagnostics.stop(outcome="PROVIDER_ATTEMPT_TIMEOUT", root_cause="PROVIDER")

    summary = summarize_diagnostics(diagnostics.path)
    fact = infer_execution_fact(
        agent_status="failed", agent_reason="llm_error", diagnostics=summary
    )
    assert inner.calls == 1
    assert summary["evaluation_limit"] is None
    assert summary["token_usage"]["provider_response_count"] == 0
    assert fact["execution_outcome"] == "PROVIDER_ATTEMPT_TIMEOUT"
    assert fact["root_cause"] == "PROVIDER"


# 功能：验证额度中断以 EVALUATION_LIMIT 独立分类且不会执行能力评分器。
# 设计：使用本地 fake adapter 写入安全额度事实，并将任何 grader 调用设为立即失败。
@pytest.mark.asyncio
async def test_capability_runner_skips_grader_for_evaluation_limit(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    class BudgetLimitedAdapter(AgentAdapter):
        """提供额度终止 artifact，验证 runner 的评分边界。"""

        model_budget_policy = {
            "max_model_responses": 39,
            "max_tokens_including_cache": 1_200_000,
        }

        # 写入受限诊断事实，并模拟 Agent 在 run loop 捕获中断后的状态。
        async def run(self, case: EvalCase, env: TrialEnvironment) -> AgentRunArtifact:
            del case
            assert env.control_dir is not None
            path = env.control_dir / ".eval_execution_diagnostics.jsonl"
            path.write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "record_type": "evaluation.limit",
                        "phase": "evaluation_budget",
                        "outcome": "TOKEN_LIMIT",
                        "completed_model_responses": 12,
                        "cumulative_tokens_including_cache": 1_200_001,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            return AgentRunArtifact(
                agent_status="failed",
                reason="runtime_error",
                outputs=[],
                workspace=str(env.workspace),
                execution_diagnostics_path=str(path),
            )

    monkeypatch.setattr(
        capability_runner,
        "grade_workspace",
        lambda *_args: pytest.fail("evaluation limit must not enter the capability grader"),
    )
    case = discover_hc_v2_test_cases()[0]
    result = await capability_runner.run_trial(
        case, BudgetLimitedAdapter(), tmp_path / "artifacts", 0
    )

    assert result.execution_outcome == "TOKEN_LIMIT"
    assert result.root_cause == "EVALUATION"
    assert result.classification == "EVALUATION_LIMIT"
    assert result.score_status == "NOT_SCORED"
    assert result.score_reason == "TOKEN_LIMIT"
    assert result.grader is None
