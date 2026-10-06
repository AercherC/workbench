"""负责 Provider 调用截止和评测额度诊断。"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.base import LLMProvider
from kama_claude.core.llm.types import LlmResponse

if TYPE_CHECKING:
    from .execution_diagnostics import ExecutionDiagnostics

class ProviderAttemptTimeout(TimeoutError):
    """provider 单次调用超过显式 attempt 截止。"""


class ProviderStreamIdleTimeout(TimeoutError):
    """provider 流在显式 idle 截止内没有新的可观测活动。"""


class EvaluationBudgetExceeded(RuntimeError):
    """明确表示评测额度中断，不将其归入 Agent 或 Provider 故障。"""

    def __init__(self, outcome: str) -> None:
        super().__init__(outcome)
        self.outcome = outcome

class DiagnosticProvider:
    """在不改变默认协议的前提下，为 provider 调用增加可选 attempt/idle 截止。"""

    # 初始化 provider 诊断包装器；None 表示只观测、不设置新截止
    def __init__(
        self,
        inner: LLMProvider,
        diagnostics: ExecutionDiagnostics,
        *,
        attempt_timeout_seconds: float | None = None,
        stream_idle_timeout_seconds: float | None = None,
        max_model_responses: int | None = None,
        max_tokens_including_cache: int | None = None,
        prompt_evidence: dict[str, str] | None = None,
    ) -> None:
        self._inner = inner
        self._diagnostics = diagnostics
        self._attempt_timeout = attempt_timeout_seconds
        self._stream_idle_timeout = stream_idle_timeout_seconds
        self._max_model_responses = max_model_responses
        self._max_tokens = max_tokens_including_cache
        self._prompt_evidence = prompt_evidence
        self._completed_model_responses = 0
        self._request_count = 0
        self._cumulative_tokens = 0
        self._token_usage_complete = True
        self._evaluation_limit_outcome: str | None = None

    # 记录单一评测额度终态并中止后续推理，不改写模型或 Provider 状态。
    def _trigger_evaluation_limit(self, outcome: str) -> None:
        if self._evaluation_limit_outcome is None:
            self._evaluation_limit_outcome = outcome
            self._diagnostics.record_evaluation_limit(
                outcome,
                completed_model_responses=self._completed_model_responses,
                cumulative_tokens_including_cache=self._cumulative_tokens,
            )
        raise EvaluationBudgetExceeded(self._evaluation_limit_outcome)

    # 在评测 wrapper 内按已完成响应检查额度，普通产品调用不传入这些可选上限。
    def _check_evaluation_budget(self) -> None:
        outcome: str | None = None
        if (
            self._max_model_responses is not None
            and self._completed_model_responses >= self._max_model_responses
        ):
            outcome = "MODEL_CALL_LIMIT"
        elif self._max_tokens is not None and not self._token_usage_complete:
            outcome = "TOKEN_USAGE_UNAVAILABLE"
        elif self._max_tokens is not None and self._cumulative_tokens >= self._max_tokens:
            outcome = "TOKEN_LIMIT"
        if self._evaluation_limit_outcome is not None:
            raise EvaluationBudgetExceeded(self._evaluation_limit_outcome)
        if outcome is not None:
            self._trigger_evaluation_limit(outcome)

    # 从完整 Provider 响应累加 token；单次在途响应可使累计值越过上限。
    def _record_completed_response(self, response: LlmResponse) -> None:
        self._completed_model_responses += 1
        usage = response.usage
        if usage is None:
            self._token_usage_complete = False
            if self._max_tokens is not None:
                self._trigger_evaluation_limit("TOKEN_USAGE_UNAVAILABLE")
            return
        values = (
            usage.input_tokens,
            usage.output_tokens,
            usage.cache_read_input_tokens,
            usage.cache_creation_input_tokens,
        )
        if any(
            not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in values
        ):
            self._token_usage_complete = False
            if self._max_tokens is not None:
                self._trigger_evaluation_limit("TOKEN_USAGE_UNAVAILABLE")
            return
        self._cumulative_tokens += sum(values)
        if self._max_tokens is not None and self._cumulative_tokens > self._max_tokens:
            # 当前 Provider 响应不可中断；其实际超额用量写入证据后立即停止 run。
            self._trigger_evaluation_limit("TOKEN_LIMIT")

    # 记录 provider 阶段并按显式配置执行 attempt/stream idle 截止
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
        self._check_evaluation_budget()
        self._request_count += 1
        evidence = self._prompt_evidence
        if evidence is not None:
            self._diagnostics.record_prompt_evidence(
                experiment_id=evidence["experiment_id"],
                arm=evidence["arm"],
                run_id=run_id,
                step=step,
                request_index=self._request_count,
                system_prompt=system,
                registered_prompt_sha256=evidence["registered_prompt_sha256"],
                appendix_sha256=evidence["appendix_sha256"],
                registered_prompt=evidence["registered_prompt_text"],
                appendix_text=evidence.get("appendix_text"),
            )
        phase_id = self._diagnostics.start_provider(run_id, step)
        task = asyncio.create_task(
            self._inner.chat(
                messages,
                tool_schemas,
                bus,
                run_id,
                step=step,
                system=system,
            )
        )
        try:
            if self._stream_idle_timeout is not None:
                waiter = self._wait_stream_idle(task, phase_id)
                if self._attempt_timeout is not None:
                    result = await asyncio.wait_for(waiter, self._attempt_timeout)
                else:
                    result = await waiter
            elif self._attempt_timeout is not None:
                result = await asyncio.wait_for(task, self._attempt_timeout)
            else:
                result = await task
        except ProviderStreamIdleTimeout:
            self._diagnostics.finish_provider(phase_id, "PROVIDER_STREAM_IDLE_TIMEOUT")
            raise
        except TimeoutError as exc:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self._diagnostics.finish_provider(phase_id, "PROVIDER_ATTEMPT_TIMEOUT")
            raise ProviderAttemptTimeout() from exc
        except asyncio.CancelledError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self._diagnostics.finish_provider(phase_id, "CANCELLED")
            raise
        except EvaluationBudgetExceeded as exc:
            self._diagnostics.finish_provider(phase_id, exc.outcome)
            raise
        except Exception:
            self._diagnostics.finish_provider(phase_id, "PROVIDER_ERROR")
            raise
        else:
            self._diagnostics.finish_provider(phase_id, "SUCCESS")
            self._record_completed_response(result)
            return result

    # 在 provider task 与流空闲截止之间等待，并在截止时取消未结算调用
    async def _wait_stream_idle(
        self,
        task: asyncio.Task[LlmResponse],
        phase_id: str,
    ) -> LlmResponse:
        assert self._stream_idle_timeout is not None
        while True:
            elapsed = time.monotonic() - self._diagnostics.provider_last_activity(phase_id)
            remaining = self._stream_idle_timeout - elapsed
            if remaining <= 0:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise ProviderStreamIdleTimeout()
            done, _ = await asyncio.wait({task}, timeout=min(remaining, 0.25))
            if done:
                return task.result()
