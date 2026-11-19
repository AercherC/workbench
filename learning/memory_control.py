"""N0/N1/N2 离线调度演练：运行原生压缩和 Dream，不评分脚本回答。"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Awaitable, Callable
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from time import perf_counter
from typing import Any, Iterator
from uuid import uuid4

from learning.memory_extraction import ProviderExtractor, Review
from learning.memory_longitudinal_eval import score_longitudinal
from learning.project_memory import MemoryDB
from learning.project_memory_runtime import ProjectRuntime
from nanobot import Nanobot
from nanobot.agent.loop import AgentLoop
from nanobot.agent.memory import MemoryStore
from nanobot.bus.queue import MessageBus
from nanobot.llm_usage.types import LLMUsage
from nanobot.providers.base import (
    LLMProvider,
    LLMResponse,
    ProviderCallContext,
    ProviderConversationState,
    RetryEventCallback,
    RetryStatusCallback,
    ToolCallRequest,
)
from nanobot.providers.generation import GenerationSettings
from nanobot.session.manager import SessionManager

# 真实抽取响应只在合成诊断中按需留存，并限制长度，避免扩散任意来源正文。
MAX_CAPTURED_EXTRACTION_RESPONSE_CHARS = 12_000


# 仅供路径演练，与原12问及未来独立测试分开；没有答案 gold。
TIMELINE = [
    {"project": "A", "text": "存储决定：项目采用 SQLite。"},
    {"project": "B", "text": "存储决定：项目采用 PostgreSQL。"},
    {"project": "A", "query": "存储采用什么？"},
    {"project": "A", "text": "修订决定：存储采用 DuckDB，替代 SQLite。"},
    {"project": "A", "query": "存储采用什么？"},
    {"project": "B", "query": "存储采用什么？"},
]


class BudgetLimitReached(RuntimeError):
    """批次预算在下一次 Provider 调用前达到阈值。"""


class RunLedger:
    """跟踪本批次各阶段用量，并在 Provider 请求边界实施 token 上限。"""

    def __init__(self, max_total_tokens: int | None, *, single_attempt: bool = False):
        self.max_total_tokens = max_total_tokens
        # 评测显式禁重试，使一次逻辑请求恰好对应一次网络尝试。
        self.single_attempt = single_attempt
        self._stage: ContextVar[str] = ContextVar(f"m1_stage_{id(self)}", default="unclassified")
        self.calls: list[dict[str, Any]] = []
        self.stop_reason: str | None = None
        self.known_total_tokens = 0
        self.unknown_usage_calls = 0

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        """把嵌套 Provider 调用归入抽取、回答或维护阶段。"""
        token = self._stage.set(name)
        try:
            yield
        finally:
            self._stage.reset(token)

    @property
    def current_stage(self) -> str:
        return self._stage.get()

    def before_call(self, estimated_request_tokens: int = 0) -> None:
        """在下一次 Provider 请求前检查已完成调用的 usage。"""
        if self.stop_reason:
            raise BudgetLimitReached(self.stop_reason)
        if self.max_total_tokens is None:
            return
        if self.unknown_usage_calls:
            self.stop_reason = "token budget cannot continue because prior usage is unknown"
        elif self.known_total_tokens + estimated_request_tokens >= self.max_total_tokens:
            self.stop_reason = (
                f"total token budget reached: {self.known_total_tokens}/"
                f"{self.max_total_tokens}"
            )
        if self.stop_reason:
            raise BudgetLimitReached(self.stop_reason)

    def raise_if_stopped(self) -> None:
        """在 SDK 内部捕获 Provider 异常后，于阶段边界结束当前批次。"""
        if self.stop_reason:
            raise BudgetLimitReached(self.stop_reason)

    def record_call(
        self,
        *,
        provider: str,
        model: str,
        stage: str,
        usage: LLMUsage | None,
        elapsed_seconds: float,
        error: str | None = None,
        finish_reason: str | None = None,
        output_tokens: int | None = None,
        tool_call_count: int | None = None,
        generation: dict[str, Any] | None = None,
        response_error: dict[str, str | None] | None = None,
    ) -> dict[str, Any]:
        """保存调用用量及响应诊断；未知用量和未返回的响应字段保持未知。"""
        row: dict[str, Any] = {
            "provider": provider,
            "model": model,
            "stage": stage,
            "elapsed_seconds": elapsed_seconds,
            "usage": usage.to_dict() if usage else None,
            "error": error,
            "finish_reason": finish_reason,
            "output_tokens": output_tokens,
            "tool_call_count": tool_call_count,
            "generation": generation,
            # 仅保留短错误分类，供离线诊断使用，不落请求正文。
            "response_error": response_error,
        }
        self.calls.append(row)
        if usage is None:
            self.unknown_usage_calls += 1
        else:
            self.known_total_tokens += usage.total_tokens
        return row

    @staticmethod
    def _usage_summary(calls: list[dict[str, Any]]) -> dict[str, Any]:
        known = [row["usage"] for row in calls if row["usage"] is not None]
        unknown = len(calls) - len(known)
        return {
            "calls": len(calls),
            "total_tokens": None if unknown else sum(value["total_tokens"] for value in known),
            "reported_tokens": sum(value["reported_tokens"] for value in known),
            "estimated_tokens": sum(value["estimated_tokens"] for value in known),
            "unknown_usage_calls": unknown,
            "elapsed_seconds": sum(float(row["elapsed_seconds"]) for row in calls),
        }

    def summary(self, calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """按阶段汇总同一批次内所有已完成调用。"""
        selected = self.calls if calls is None else calls
        stages = sorted({row["stage"] for row in selected})
        return {
            "total": self._usage_summary(selected),
            "by_stage": {stage: self._usage_summary(
                [row for row in selected if row["stage"] == stage]
            ) for stage in stages},
            "total_token_budget": self.max_total_tokens,
            "known_tokens_before_stop": sum(
                row["usage"]["total_tokens"] for row in selected if row["usage"] is not None
            ),
            "unknown_usage_calls": sum(row["usage"] is None for row in selected),
            "estimated_cost_usd": None,
        }


class BudgetedProvider(LLMProvider):
    """包装现有 Provider；调用前检查共享预算，调用后记录 SDK usage。"""

    def __init__(
        self,
        delegate: LLMProvider,
        ledger: RunLedger,
        request_log: list[dict[str, Any]],
        *,
        capture_request_content: bool,
        capture_extraction_response: bool = False,
        estimate_input_tokens: Callable[[list[dict[str, Any]], list[dict[str, Any]] | None], int] | None = None,
    ):
        super().__init__(
            api_key=delegate.api_key,
            api_base=delegate.api_base,
            provider_name=delegate.provider_name,
        )
        self.delegate = delegate
        self.ledger = ledger
        self.request_log = request_log
        self.capture_request_content = capture_request_content
        self.capture_extraction_response = capture_extraction_response
        self.estimate_input_tokens = estimate_input_tokens
        self.generation = delegate.generation

    def get_default_model(self) -> str:
        return self.delegate.get_default_model()

    def can_resume_conversation_state(
        self, state: ProviderConversationState, model: str | None = None,
    ) -> bool:
        return self.delegate.can_resume_conversation_state(state, model)

    def supports_native_compaction(self, model: str | None = None) -> bool:
        return self.delegate.supports_native_compaction(model)

    def supports_pre_request_compaction(self, model: str | None = None) -> bool:
        return self.delegate.supports_pre_request_compaction(model)

    async def _call(
        self,
        method: Callable[..., Awaitable[LLMResponse]],
        kwargs: dict[str, Any],
    ) -> LLMResponse:
        """记录实际调用参数和响应诊断；上游异常的 usage 保持未知。"""
        stage = self.ledger.current_stage
        messages = kwargs.get("messages", [])
        tools = kwargs.get("tools")
        model = kwargs.get("model") or self.delegate.get_default_model()
        request = {"stage": stage, "model": model}
        configured_generation = self.delegate.generation
        generation = {
            "call": {
                "model": model,
                "max_tokens": kwargs.get("max_tokens"),
                "temperature": kwargs.get("temperature"),
                "reasoning_effort": kwargs.get("reasoning_effort"),
            },
            "provider_preset": {
                "max_tokens": configured_generation.max_tokens,
                "temperature": configured_generation.temperature,
                "reasoning_effort": configured_generation.reasoning_effort,
            },
        }
        request["generation"] = generation
        if self.capture_request_content:
            request["messages"] = deepcopy(messages)
            request["tools"] = deepcopy(tools)
        # 默认沿用旧评测的字符上界；明确提供计数器的文本评测可用 tokenizer 估计。
        input_reserve = (self.estimate_input_tokens(messages, tools) if self.estimate_input_tokens is not None
                         else len(json.dumps({"messages": messages, "tools": tools}, ensure_ascii=False)))
        reserve = input_reserve + int(kwargs.get("max_tokens") or configured_generation.max_tokens)
        self.ledger.before_call(reserve if self.ledger.single_attempt else 0)
        started = perf_counter()
        try:
            response = await method(**kwargs)
        except Exception as exc:
            elapsed = perf_counter() - started
            request.update({
                "elapsed_seconds": elapsed,
                "error": f"{type(exc).__name__}: {exc}",
                "usage": None,
                "finish_reason": None,
                "output_tokens": None,
                "tool_call_count": None,
            })
            self.request_log.append(request)
            self.ledger.record_call(provider=self.provider_name, model=model, stage=stage,
                usage=None, elapsed_seconds=elapsed, error=type(exc).__name__,
                generation=generation)
            raise
        elapsed = perf_counter() - started
        try:
            usage = (response.usage if response.finish_reason == "error"
                     else self.delegate._usage_for_call(response, kwargs))
        except Exception:
            usage = None
        response.usage = usage
        output_tokens = usage.output_tokens if usage is not None else None
        tool_call_count = len(response.tool_calls)
        request.update({"elapsed_seconds": elapsed,
                        "usage": usage.to_dict() if usage else None,
                        "finish_reason": response.finish_reason,
                        "output_tokens": output_tokens,
                        "tool_call_count": tool_call_count,
                        "response_error_kind": response.error_kind,
                        "response_error_type": response.error_type,
                        "response_error_code": response.error_code})
        if (stage == "extraction" and self.capture_extraction_response
                and response.content is not None):
            request["response_content"] = response.content[:MAX_CAPTURED_EXTRACTION_RESPONSE_CHARS]
            request["response_content_truncated"] = (
                len(response.content) > MAX_CAPTURED_EXTRACTION_RESPONSE_CHARS
            )
        self.request_log.append(request)
        self.ledger.record_call(provider=self.provider_name, model=model, stage=stage,
            usage=usage, elapsed_seconds=elapsed, finish_reason=response.finish_reason,
            output_tokens=output_tokens, tool_call_count=tool_call_count,
            generation=generation, response_error={"kind": response.error_kind,
                "type": response.error_type, "code": response.error_code})
        return response

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        tool_choice: str | dict[str, Any] | None = None,
    ) -> LLMResponse:
        kwargs = {"messages": messages, "tools": tools, "model": model,
            "max_tokens": max_tokens, "temperature": temperature,
            "reasoning_effort": reasoning_effort, "tool_choice": tool_choice}
        return await self._call(self.delegate.chat, kwargs)

    async def chat_stream_with_retry(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: object = None,
        temperature: object = None,
        reasoning_effort: object = None,
        tool_choice: str | dict[str, Any] | None = None,
        on_content_delta: Callable[[str], Awaitable[None]] | None = None,
        on_thinking_delta: Callable[[str], Awaitable[None]] | None = None,
        on_tool_call_delta: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        on_stream_recover: Callable[[], Awaitable[None]] | None = None,
        retry_mode="standard",
        on_retry_wait: RetryEventCallback | None = None,
        provider_context: ProviderCallContext | None = None,
        on_retry_exhausted: RetryEventCallback | None = None,
        on_retry_status: RetryStatusCallback | None = None,
    ) -> LLMResponse:
        kwargs = {"messages": messages, "tools": tools, "model": model,
            "max_tokens": max_tokens, "temperature": temperature,
            "reasoning_effort": reasoning_effort, "tool_choice": tool_choice,
            "on_content_delta": on_content_delta, "on_thinking_delta": on_thinking_delta,
            "on_tool_call_delta": on_tool_call_delta, "on_stream_recover": on_stream_recover,
            "retry_mode": retry_mode, "on_retry_wait": on_retry_wait,
            "provider_context": provider_context, "on_retry_exhausted": on_retry_exhausted,
            "on_retry_status": on_retry_status}
        if self.ledger.single_attempt:
            # SDK 的 max_retries=0；跳过生产重试链及其图片降级重放。
            for key in ("retry_mode", "on_retry_wait", "on_retry_exhausted", "on_retry_status", "on_stream_recover"):
                kwargs.pop(key, None)
            for key in ("max_tokens", "temperature"):
                if kwargs[key] is None:
                    kwargs[key] = getattr(self.generation, key)
            context = kwargs.pop("provider_context", None)
            method = self.delegate.chat_stream
            if context is not None:
                kwargs["provider_context"] = context
                method = self.delegate.chat_stream_with_context
            return await self._call(method, kwargs)
        return await self._call(self.delegate.chat_stream_with_retry, kwargs)


class ControlProvider(LLMProvider):
    """基于请求内容提供固定离线响应，不参与调度状态或请求报告。"""

    def __init__(self, *, role: str = "agent"):
        super().__init__(provider_name="scripted")
        self.generation = GenerationSettings(temperature=0, max_tokens=1500)
        self.role = role

    def get_default_model(self) -> str:
        return "scripted-control"

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> LLMResponse:
        if self.role == "extract":
            item = json.loads(messages[-1]["content"])
            raw = item["raw"]
            if raw.endswith("？"):
                return LLMResponse(content='{"candidates": []}')
            payload = dict(kind="decision", text=raw, quote=raw, source=item["source"],
                key_proposal="untrusted-storage", effective=None,
                revision=raw.startswith("修订决定："), shared=False)
            return LLMResponse(content=json.dumps({"candidates": [payload]}, ensure_ascii=False))
        if any(str(message.get("content", "")).startswith(
                "Create a compact replacement checkpoint for this session.")
                for message in messages):
            # 从真实压缩请求提取文本，未用题本答案或直接写原生记忆文件。
            raw = "\n".join(str(m.get("content", "")) for m in messages if m["role"] == "user")
            lines = re.findall(r"(?:存储决定：|修订决定：|数据库当前方案：)[^\n]*", raw)
            return LLMResponse(content="\n".join("- [durable] " + x for x in lines) or "(nothing)")
        if (messages[-1].get("role") != "tool"
                and any("You are running Dream." in str(message.get("content", ""))
                        for message in messages)):
            history = str(messages[-1]["content"]).split("## Conversation History", 1)[-1]
            history = "\n".join(re.findall(r"- \[durable\] [^\n]+", history))
            return LLMResponse(content=None, tool_calls=[ToolCallRequest("dream-write", "write_file",
                {"path": "memory/MEMORY.md", "content": history})])
        return LLMResponse(content="脚本完成；不作为真实问答评分。")


async def consolidate(
    loop: AgentLoop,
    bot: Nanobot,
    session: str,
    *,
    ledger: RunLedger | None = None,
    dream_max_iterations: int | None = None,
) -> dict:
    """运行原生整理；可单独限定串行 Dream 迭代数，结束后恢复回答配置。"""
    if dream_max_iterations is not None and dream_max_iterations <= 0:
        raise ValueError("dream_max_iterations must be positive")
    with ledger.stage("compaction") if ledger else nullcontext():
        summary = await bot.runtime.compact_idle_session(session)
    if ledger:
        ledger.raise_if_stopped()
    store = loop.context.memory
    prepared = store.build_dream_prompt()
    before = store.get_last_dream_cursor()
    completed, tools_used = False, []
    reason, stop_reason = None, None
    iterations = loop.max_iterations if dream_max_iterations is None else dream_max_iterations
    if prepared:
        prompt, cursor = prepared
        runtime = loop.dream_runtime()
        if runtime is not None and ledger is not None:
            # 独立 preset 可产生新 Provider；不能让它绕过本批共享账本。
            provider = runtime.provider
            if not isinstance(provider, BudgetedProvider) or provider.ledger is not ledger:
                current = loop.provider
                if not isinstance(current, BudgetedProvider) or current.ledger is not ledger:
                    raise ValueError("Dream ledger requires the control BudgetedProvider")
                runtime = replace(runtime, provider=BudgetedProvider(
                    provider, ledger, current.request_log,
                    capture_request_content=current.capture_request_content,
                ))
        # 原生默认键精度为秒；离线连续调度使用唯一后缀，防止同秒继承上次工具预算。
        previous_iterations = loop.max_iterations
        try:
            # LLMRuntime 不承载迭代数；此入口串行运行，使用现有 setter 并在异常时恢复。
            loop.set_runtime_max_iterations(iterations)
            with ledger.stage("dream") if ledger else nullcontext():
                key = store.dream_session_key() + "-" + uuid4().hex
                # 当前运行时须先声明维护身份；旧基线保留它真实的原生行为。
                if (Path(__import__("nanobot").__file__).parent / "session/dream.py").exists():
                    from nanobot.session.dream import prepare_dream_session
                    await prepare_dream_session(loop.sessions, key)
                response = await loop.process_direct(prompt,
                    session_key=key,
                    ephemeral=True, tools=store.build_dream_tools(), runtime=runtime)
        finally:
            loop.set_runtime_max_iterations(previous_iterations)
        if ledger:
            ledger.raise_if_stopped()
        completed = MemoryStore.dream_run_completed(response)
        stop_reason = response.metadata.get("_stop_reason") if response else None
        reason = None if completed else MemoryStore.dream_incompletion_reason(response)
        # 原生 OutboundMessage 通常不带工具明细；空列表不能证明工具未执行。
        tools_used = response.metadata.get("tools_used", []) if response else []
        if completed:
            store.set_last_dream_cursor(cursor)
        store.compact_history()
    return {"summary": summary, "history": bot.memory.read_history(), "dream_input": prepared,
        "dream_completed": completed, "dream_cursor_before": before,
        "dream_cursor_after": store.get_last_dream_cursor(), "dream_tools": tools_used,
        "dream_stop_reason": stop_reason, "dream_incompletion_reason": reason,
        "dream_max_iterations": iterations,
        "native_memory": bot.memory.read()}


def _event_session(event: dict[str, Any]) -> str:
    """按题本显式会话运行；旧入口保留原 source/query 键。"""
    if isinstance(event.get("session"), str) and event["session"]:
        return event["session"]
    project = event["project"]
    return f"{project}-{'query' if 'query' in event else 'source'}"


async def run_control(
    output: Path,
    *,
    review_inputs: dict | None = None,
    fixture: dict[str, Any] | None = None,
    answer_annotations: dict[str, dict[str, Any]] | None = None,
    review_label: str | None = None,
    groups: tuple[str, ...] | None = None,
    answer_provider: LLMProvider | None = None,
    extraction_provider: LLMProvider | None = None,
    model: str | None = None,
    model_preset: str | None = None,
    context_window_tokens: int = 200_000,
    max_total_tokens: int | None = None,
    capture_requests: bool | None = None,
    capture_extraction_response: bool = False,
    dream_max_iterations: int | None = None,
) -> dict:
    """重放选定对照组；可注入 Provider，gold 只进入离线评分器。"""
    if max_total_tokens is not None and max_total_tokens <= 0:
        raise ValueError("max_total_tokens must be positive")
    if dream_max_iterations is not None and dream_max_iterations <= 0:
        raise ValueError("dream_max_iterations must be positive")
    output.mkdir(parents=True, exist_ok=False)
    timeline = fixture["events"] if fixture else TIMELINE
    projects = sorted({event["project"] for event in timeline})
    has_injected_provider = answer_provider is not None or extraction_provider is not None
    selected_groups = groups or (("N1", "N2") if has_injected_provider else ("N0", "N1", "N2"))
    if not selected_groups or any(group not in {"N0", "N1", "N2"} for group in selected_groups):
        raise ValueError("groups must select one or more of N0, N1, N2")
    timeline_id = fixture.get("id") if fixture else "native-control-v1"
    mode = "provider-injected" if has_injected_provider else "scripted"
    generation = answer_provider.generation if answer_provider else GenerationSettings(
        temperature=0, max_tokens=1500)
    active_provider = answer_provider or extraction_provider
    active_model = model or (active_provider.get_default_model() if active_provider else "scripted-control")
    review_label = review_label or ("external host review" if review_inputs else "pending only")
    capture_request_content = (mode == "scripted") if capture_requests is None else capture_requests
    ledger = RunLedger(max_total_tokens)
    started_at = perf_counter()
    logical_times = {
        event.get("id", f"event_{step}"): f"T{step + 1:02d}"
        for step, event in enumerate(timeline)
    }
    report = {"mode": mode, "timeline_id": timeline_id,
        "timeline": timeline,
        "conditions": {"groups": list(selected_groups), "model": active_model,
            "model_preset": model_preset,
            "provider": active_provider.provider_name if active_provider else "scripted",
            "max_iterations": 2, "context_window_tokens": context_window_tokens,
            "dream_max_iterations": dream_max_iterations if dream_max_iterations is not None else 2,
            "output_tokens": generation.max_tokens, "temperature": generation.temperature,
            "m1_context_chars": 4000, "extraction_input_chars": 6000,
            "maintenance": "compact and Dream after each evidence turn, before next query",
            "review": "one caller-supplied host review condition", "review_label": review_label,
            "auto_approve": False,
            "capture_extraction_response": capture_extraction_response,
            "review_inputs": review_inputs or {},
            "total_token_budget": max_total_tokens}, "groups": {},
        "quality": {k: None for k in ("extraction_precision", "missed_gold", "qa_accuracy",
            "refusal", "citation_support", "recall_at_5", "ndcg_at_5", "cost", "latency")}}
    report["completed_groups"] = []
    report["stop_reason"] = None
    report["provider_close_errors"] = []
    try:
        for group in selected_groups:
            group_started = perf_counter()
            call_start = len(ledger.calls)
            directory = output / group
            directory.mkdir()
            db = MemoryDB(directory / "memory.sqlite") if group == "N2" else None
            bots: dict[str, Nanobot] = {}
            loops: dict[str, AgentLoop] = {}
            providers: dict[str, BudgetedProvider] = {}
            runtimes: dict[str, ProjectRuntime] = {}
            request_logs: dict[str, list[dict[str, Any]]] = {}
            extraction_log: list[dict[str, Any]] = []
            extraction = BudgetedProvider(
                extraction_provider or (answer_provider if answer_provider else ControlProvider(role="extract")),
                ledger, extraction_log, capture_request_content=capture_request_content,
                capture_extraction_response=capture_extraction_response,
            )
            events: list[dict[str, Any]] = []
            reviews: list[dict[str, Any]] = []
            source_events: dict[str, dict[str, Any]] = {}
            consumed: list[dict[str, Any]] = []
            proposal_rows: list[dict[str, Any]] = []
            source_count: int | None = None
            memory_count: int | None = None
            group_stop_reason: str | None = None
            try:
                for project in projects:
                    slot = "shared" if group == "N0" else project
                    if slot in bots:
                        continue
                    request_logs[slot] = []
                    provider = BudgetedProvider(
                        answer_provider or ControlProvider(), ledger, request_logs[slot],
                        capture_request_content=capture_request_content,
                    )
                    providers[slot] = provider
                    if db:
                        identity = db.register(directory / slot)
                        for event in timeline:
                            if event["project"] == project:
                                db.bind(_event_session(event), identity)
                        runtime = ProjectRuntime(
                            db, identity, provider, ProviderExtractor(extraction),
                            model=model or provider.get_default_model(),
                            context_window_tokens=context_window_tokens,
                            publish_reports=False,  # 控制评测保留逐条显式审核。
                        )
                        runtimes[slot] = runtime
                        bots[slot], loops[slot] = runtime.bot, runtime.loop
                    else:
                        workspace = directory / slot
                        loop = AgentLoop(
                            bus=MessageBus(), provider=provider, workspace=workspace,
                            model=model or provider.get_default_model(), max_iterations=2,
                            restrict_to_workspace=True, context_window_tokens=context_window_tokens,
                            session_manager=SessionManager(
                                workspace, sessions_root=directory / "sessions" / slot),
                        )
                        bots[slot], loops[slot] = Nanobot(loop), loop

                for step, event in enumerate(timeline):
                    project = event["project"]
                    slot = "shared" if group == "N0" else project
                    bot, loop, provider = bots[slot], loops[slot], providers[slot]
                    session = _event_session(event)
                    event_id = event.get("id", f"event_{step}")
                    logical_time = logical_times[event_id]
                    is_query = "query" in event
                    text = event.get("query" if is_query else "text", "")
                    anchor = event.get("time_anchor") if is_query else None
                    query_logical_time = logical_times[anchor] if anchor else logical_time
                    if is_query:
                        sent_text = (
                            f"回答截至逻辑时点 {query_logical_time} 已知的信息。\n原问题：{text}"
                            if anchor else
                            f"当前逻辑时点为 {logical_time}，请按当前情况回答。\n原问题：{text}"
                        )
                    else:
                        sent_text = f"{text} [发生于逻辑时点 {logical_time}]"
                    item: dict[str, Any] = {
                        "step": step,
                        "id": event_id,
                        "kind": "query" if is_query else "evidence",
                        "project": project,
                        "session": session,
                        "logical_time": logical_time,
                        "sent_text": sent_text,
                        "status": "started",
                    }
                    if is_query:
                        item.update({"query": text, "time_anchor": anchor,
                                     "query_logical_time": query_logical_time})
                    else:
                        item["evidence"] = text
                    events.append(item)
                    started = perf_counter()
                    retrieval = None
                    query_at = None
                    try:
                        if is_query and db:
                            if anchor:
                                if anchor not in source_events:
                                    raise ValueError(
                                        f"time anchor must refer to an earlier evidence event: {anchor}")
                                query_at = source_events[anchor]["observed"]
                            # 逻辑时点说明不进入 FTS 查询，N1/N2 仍使用同一问题正文。
                            retrieval = db.retrieve(session, text, at=query_at, budget=3500)
                        with ledger.stage("answer"):
                            if is_query and db:
                                result = await runtimes[slot].run(
                                    session, sent_text, at=query_at, retrieval_query=text)
                            else:
                                result = await bot.run(sent_text, session_key=session)
                        item.update({
                            "result": result.content,
                            "answer": result.content if is_query else None,
                            "usage": result.usage.to_dict() if result.usage else None,
                            "query_at": query_at,
                            "elapsed_seconds": perf_counter() - started,
                        })
                        if retrieval is not None:
                            item["retrieval"] = retrieval
                        if result.error:
                            raise RuntimeError(result.error)

                        if not is_query and db:
                            rt = runtimes[slot]
                            with ledger.stage("extraction"):
                                synced = (await rt.sync()).get(session)
                            ledger.raise_if_stopped()
                            if synced is None or not synced.consumed:
                                raise RuntimeError((synced and synced.error) or "memory sync pending")
                            source_row = db.db.execute("""SELECT id,observed,position FROM sources
                                WHERE session=? AND generation=? AND position<? AND role='user' AND raw=?
                                ORDER BY position DESC LIMIT 1""",
                                (session, synced.generation, synced.cursor, sent_text)).fetchone()
                            if source_row is None:
                                raise ValueError(f"evidence did not reach M1 source store: {event_id}")
                            source_events[event_id] = {
                                "source": source_row["id"], "observed": source_row["observed"],
                                "session": session, "position": source_row["position"],
                                "raw": sent_text,
                            }
                            supplied = (review_inputs or {}).get(event_id,
                                (review_inputs or {}).get(str(step)))
                            if supplied:
                                for candidate in Review(db).list():
                                    if candidate["source"] != source_row["id"]:
                                        continue
                                    # 审核身份和修订授权来自调用者，不从 gold 推导。
                                    review_start = perf_counter()
                                    Review(db).decide(candidate["id"], **supplied)
                                    reviews.append({"step": step, "event": event_id,
                                        "candidate": candidate["id"], "input": supplied,
                                        "elapsed_seconds": perf_counter() - review_start})
                            rt._remove_context()
                            try:
                                maintenance_started = perf_counter()
                                item["maintenance"] = await consolidate(
                                    loop, bot, session, ledger=ledger,
                                    dream_max_iterations=dream_max_iterations)
                                item["maintenance_elapsed_seconds"] = perf_counter() - maintenance_started
                            finally:
                                rt._remove_context = bot.runtime.add_context_provider(rt.context)
                            ledger.raise_if_stopped()
                            with ledger.stage("extraction"):
                                synced = (await rt.sync()).get(session)
                            ledger.raise_if_stopped()
                            # 整理可能没有新增待办；存在时须消费该会话本轮快照。
                            if synced is not None and not synced.consumed:
                                raise RuntimeError(synced.error or "memory sync pending")
                        elif not is_query:
                            maintenance_started = perf_counter()
                            item["maintenance"] = await consolidate(
                                loop, bot, session, ledger=ledger,
                                dream_max_iterations=dream_max_iterations)
                            item["maintenance_elapsed_seconds"] = perf_counter() - maintenance_started
                        item["status"] = "completed"
                    except BudgetLimitReached as exc:
                        item["status"] = "stopped"
                        item["error"] = str(exc)
                        item.setdefault("elapsed_seconds", perf_counter() - started)
                        group_stop_reason = str(exc)
                        break
                    except Exception as exc:
                        if ledger.stop_reason:
                            item["status"] = "stopped"
                            item["error"] = ledger.stop_reason
                            group_stop_reason = ledger.stop_reason
                        else:
                            item["status"] = "failed"
                            item["error"] = f"{type(exc).__name__}: {exc}"
                            group_stop_reason = item["error"]
                        item.setdefault("elapsed_seconds", perf_counter() - started)
                        break
            finally:
                if db:
                    for step, event in enumerate(timeline):
                        if "text" not in event:
                            continue
                        event_id = event.get("id", f"event_{step}")
                        sent = next((item.get("sent_text") for item in events
                                     if item.get("id") == event_id), None)
                        count = 0 if sent is None else db.db.execute(
                            "SELECT count(*) FROM sources WHERE role='user' AND session=? AND raw=?",
                            (_event_session(event), sent),
                        ).fetchone()[0]
                        consumed.append({"step": step, "event": event_id, "count": count})
                    proposal_rows = [dict(row) for row in db.db.execute("SELECT * FROM proposals")]
                    source_count = db.db.execute("SELECT count(*) FROM sources").fetchone()[0]
                    memory_count = db.db.execute("SELECT count(*) FROM memories").fetchone()[0]
                for slot, bot in bots.items():
                    if slot in runtimes:
                        await runtimes[slot].close()
                    else:
                        await bot.aclose()
                if db:
                    db.close()

            group_calls = ledger.calls[call_start:]
            group_report = {
                "status": "stopped" if group_stop_reason else "completed",
                "stop_reason": group_stop_reason,
                "events": events,
                "reviews": reviews,
                "source_events": source_events,
                "sync": {
                    "expected_evidence": sum("text" in event for event in timeline),
                    "actual_evidence": sum(row["count"] for row in consumed) if db else None,
                    "per_input": consumed,
                    "lost": sum(max(0, 1 - row["count"]) for row in consumed) if db else None,
                    "duplicates": sum(max(0, row["count"] - 1) for row in consumed) if db else None,
                },
                "requests": request_logs,
                "extraction_requests": extraction_log,
                "proposals": proposal_rows,
                "source_count": source_count,
                "memory_count": memory_count,
                "usage": ledger.summary(group_calls),
                "total_elapsed_seconds": perf_counter() - group_started,
            }
            if db and fixture:
                group_report["longitudinal_score"] = score_longitudinal(
                    fixture, group_report, answer_annotations=answer_annotations)
            report["groups"][group] = group_report
            if group_stop_reason:
                report["stop_reason"] = group_stop_reason
                break
            report["completed_groups"].append(group)
    except Exception as exc:
        report["stop_reason"] = f"{type(exc).__name__}: {exc}"
    finally:
        seen_providers: set[int] = set()
        for provider in (answer_provider, extraction_provider):
            if provider is None or id(provider) in seen_providers:
                continue
            seen_providers.add(id(provider))
            try:
                await provider.aclose()
            except Exception as exc:
                report["provider_close_errors"].append(type(exc).__name__)
        report["total_elapsed_seconds"] = perf_counter() - started_at
        report["usage"] = ledger.summary()
        report["stop_reason"] = report["stop_reason"] or ledger.stop_reason
        (output / "control.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return report


def main() -> None:
    """默认运行脚本；真实 Provider 需显式指定配置、preset 与批次 token 上限。"""
    import asyncio

    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--review-input", type=Path)
    parser.add_argument("--timeline", type=Path)
    parser.add_argument("--answer-annotations", type=Path)
    parser.add_argument("--review-label")
    parser.add_argument("--groups", help="comma-separated N0/N1/N2 selection")
    parser.add_argument("--provider-config", type=Path,
                        help="opt in to a configured Provider; loads only when explicitly supplied")
    parser.add_argument("--preset", help="configured model preset for provider mode")
    parser.add_argument("--total-token-budget", type=int,
                        help="shared reported/estimated token cap for one batch")
    parser.add_argument("--capture-extraction-response", action="store_true",
                        help="retain a bounded extraction response for controlled synthetic diagnostics")
    parser.add_argument("--dream-max-iterations", type=int,
                        help="explicit serial Dream iteration cap; answer/extraction settings stay unchanged")
    args = parser.parse_args()
    if args.provider_config and (not args.preset or args.total_token_budget is None):
        parser.error("--provider-config requires --preset and --total-token-budget")
    if args.total_token_budget is not None and args.total_token_budget <= 0:
        parser.error("--total-token-budget must be positive")
    if args.dream_max_iterations is not None and args.dream_max_iterations <= 0:
        parser.error("--dream-max-iterations must be positive")
    decisions = json.loads(args.review_input.read_text(encoding="utf-8")) if args.review_input else None
    fixture = json.loads(args.timeline.read_text(encoding="utf-8")) if args.timeline else None
    annotations = json.loads(args.answer_annotations.read_text(encoding="utf-8")) if args.answer_annotations else None
    selected_groups = tuple(group.strip() for group in args.groups.split(",")) if args.groups else None
    provider_options: dict[str, Any] = {}
    if args.provider_config:
        # 仅显式 provider mode 读取用户指定配置；本脚本默认不会解析配置或读取凭据。
        from nanobot.providers.factory import load_provider_snapshot

        snapshot = load_provider_snapshot(args.provider_config, preset_name=args.preset)
        selected_groups = selected_groups or ("N1", "N2")
        provider_options = {
            "answer_provider": snapshot.provider,
            "extraction_provider": snapshot.provider,
            "model": snapshot.model,
            "model_preset": snapshot.model_preset,
            "context_window_tokens": snapshot.context_window_tokens,
            "max_total_tokens": args.total_token_budget,
            "capture_extraction_response": args.capture_extraction_response,
        }
    asyncio.run(run_control(
        args.output, review_inputs=decisions, fixture=fixture,
        answer_annotations=annotations, review_label=args.review_label,
        groups=selected_groups, **provider_options,
        dream_max_iterations=args.dream_max_iterations,
    ))
    if args.provider_config:
        print("N1/N2 provider run recorded; semantic QA remains N/A without external annotations")
    else:
        print("N0/N1/N2 scripted paths recorded; semantic QA remains N/A without external annotations")


if __name__ == "__main__":
    main()
