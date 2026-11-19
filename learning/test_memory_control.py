"""对照入口验证真实原生整理、时间先后和独立人工审核记录。"""

import json
import re
from pathlib import Path

import pytest

from learning.memory_control import (
    MAX_CAPTURED_EXTRACTION_RESPONSE_CHARS,
    BudgetedProvider,
    BudgetLimitReached,
    ControlProvider,
    RunLedger,
    consolidate,
    run_control,
)
from learning.project_memory import Candidate, MemoryDB
from learning.project_memory_runtime import ProjectRuntime
from nanobot import Nanobot
from nanobot.agent.loop import AgentLoop
from nanobot.bus.queue import MessageBus
from nanobot.config.schema import ModelPresetConfig
from nanobot.llm_usage.types import LLMUsage
from nanobot.providers.base import LLMProvider, LLMResponse, ToolCallRequest
from nanobot.providers.factory import ProviderSnapshot
from nanobot.providers.generation import GenerationSettings
from nanobot.runtime_context import RUNTIME_CONTEXT_HISTORY_META
from nanobot.session.state import SessionOperationQueueFullError


class ArchiveEchoProvider(ControlProvider):
    """把收到的归档输入原样带入 summary 和 Dream，暴露注入是否被隔离。"""

    def __init__(self):
        super().__init__()
        self.requests = []

    async def chat(self, messages, tools=None, **kwargs):
        compact = any("Create a compact replacement checkpoint for this session."
                      in str(message.get("content", "")) for message in messages)
        dream = any("You are running Dream." in str(message.get("content", ""))
                    for message in messages)
        if compact:
            self.requests.append({"phase": "compact", "messages": json.loads(json.dumps(messages)),
                                  "tools": json.loads(json.dumps(tools)), "settings": kwargs})
            transcript = "\n".join(
                str(message.get("content", ""))
                for message in messages[:-1]
                if message.get("role") == "user"
            )
            return LLMResponse(content=f"ARCHIVE_ECHO_START\n{transcript}\nARCHIVE_ECHO_END")
        if dream and messages[-1]["role"] != "tool":
            self.requests.append({"phase": "dream", "messages": json.loads(json.dumps(messages)),
                                  "tools": json.loads(json.dumps(tools)), "settings": kwargs})
            return LLMResponse(content=None, tool_calls=[ToolCallRequest(
                "dream-write", "write_file", {
                    "path": "memory/MEMORY.md",
                    "content": messages[-1]["content"],
                },
            )])
        self.requests.append({"phase": "answer", "messages": json.loads(json.dumps(messages)),
                              "tools": json.loads(json.dumps(tools)), "settings": kwargs})
        return await super().chat(messages, tools=tools, **kwargs)


class PipelineProvider(LLMProvider):
    """以显式 usage 驱动离线回答、抽取、压缩与 Dream 工具循环。"""

    def __init__(self, *, tokens: int = 10):
        super().__init__(provider_name="fake-pipeline")
        self.generation = GenerationSettings(temperature=0, max_tokens=1500)
        self.tokens = tokens
        self.calls = 0

    def get_default_model(self) -> str:
        return "fake-pipeline-model"

    def _response(self, content: str | None = None, tool_calls=None) -> LLMResponse:
        self.calls += 1
        return LLMResponse(content=content, tool_calls=tool_calls or [],
            usage=LLMUsage.reported(input_tokens=self.tokens - 2, output_tokens=2))

    async def chat(self, messages, tools=None, **kwargs) -> LLMResponse:
        contents = [str(message.get("content", "")) for message in messages]
        last = messages[-1]
        dream = any("You are running Dream." in content for content in contents)
        if dream:
            if last.get("role") == "tool":
                return self._response("Dream completed")
            history = "\n".join(contents)
            durable = "\n".join(re.findall(r"- \[durable\] [^\n]+", history))
            return self._response(tool_calls=[ToolCallRequest("dream-write", "write_file", {
                "path": "memory/MEMORY.md", "content": durable,
            })])
        if any("Create a compact replacement checkpoint for this session." in content
               for content in contents):
            raw = "\n".join(contents)
            lines = re.findall(r"(?m)^(?:存储决定：|修订决定：|数据库当前方案：)[^\n]*", raw)
            summary = "\n".join("- [durable] " + line for line in lines)
            return self._response(summary or "(nothing to archive)")
        if last.get("role") == "user":
            try:
                evidence = json.loads(str(last.get("content", "")))
            except json.JSONDecodeError:
                evidence = None
            if isinstance(evidence, dict) and {"source", "role", "raw", "observed"} <= set(evidence):
                raw = evidence["raw"]
                if not raw.startswith(("存储决定：", "修订决定：", "数据库当前方案：")):
                    return self._response(json.dumps({"candidates": []}))
                candidate = {
                    "kind": "decision", "text": raw, "key_proposal": "untrusted-storage",
                    "quote": raw, "source": evidence["source"], "effective": None,
                    "revision": raw.startswith("修订决定："), "shared": False,
                }
                return self._response(json.dumps({"candidates": [candidate]}, ensure_ascii=False))
        return self._response("Fake answer; excluded from semantic QA scoring.")


class DreamStepsProvider(PipelineProvider):
    """真实工具读→写→终答；两轮耗尽后即使写入和收尾成功也不能推进游标。"""

    def __init__(self, mode="write"):
        super().__init__()
        self.mode = mode
        self.dream_calls = 0

    async def chat(self, messages, tools=None, **kwargs):
        if not any("You are running Dream." in str(m.get("content", "")) for m in messages):
            return await super().chat(messages, tools=tools, **kwargs)
        self.dream_calls += 1
        if self.mode == "no-change" or not tools or self.dream_calls > 2:
            return self._response("No further changes needed.")
        if self.mode == "error" and self.dream_calls == 2:
            return LLMResponse(content="scripted provider failure", finish_reason="error",
                               usage=LLMUsage.reported(input_tokens=8, output_tokens=2))
        if self.dream_calls == 1:
            return self._response(tool_calls=[ToolCallRequest("read", "read_file", {
                "path": "memory/MEMORY.md",
            })])
        return self._response(tool_calls=[ToolCallRequest("write", "write_file", {
            "path": "memory/MEMORY.md", "content": "Dream preserved the synthetic decision.",
        })])


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,iterations,completed,reason", [
    ("write", 2, False, "max_iterations"),
    ("write", 3, True, "completed"),
    ("no-change", 2, True, "completed"),
    ("error", 3, False, "error"),
])
async def test_dream_runtime_and_cursor_follow_runner_completion(tmp_path, mode, iterations, completed, reason):
    """独立 Dream preset 仍受共享账本覆盖；真实 Runner 决定游标，回答配置总会恢复。"""
    ledger, requests = RunLedger(10_000), []
    answer = BudgetedProvider(PipelineProvider(), ledger, requests, capture_request_content=True)
    dream = DreamStepsProvider(mode)
    loop = AgentLoop(bus=MessageBus(), provider=answer, workspace=tmp_path,
        max_iterations=2, restrict_to_workspace=True, dream_model_preset="dream",
        model_presets={"dream": ModelPresetConfig(model="dream-model", max_tokens=700)},
        preset_snapshot_loader=lambda name: ProviderSnapshot(
            provider=dream, model="dream-model", context_window_tokens=200_000,
            signature=("scripted-dream",), generation=GenerationSettings(
                max_tokens=700, temperature=0, reasoning_effort="none"), model_preset=name))
    bot = Nanobot(loop)
    store = loop.context.memory
    store.write_memory("Original memory.")
    cursor = store.append_history("Synthetic decision awaiting Dream.")
    try:
        result = await consolidate(loop, bot, "empty", ledger=ledger,
                                   dream_max_iterations=iterations)
        assert result["dream_completed"] is completed
        assert result["dream_stop_reason"] == reason
        assert result["dream_cursor_after"] == (cursor if completed else 0)
        assert result["dream_incompletion_reason"] == (None if completed else f"stop_reason: {reason}")
        assert loop.max_iterations == 2
        assert loop.subagents.max_iterations == 2
        assert loop.provider is answer
        if mode == "write":
            assert store.read_memory() == "Dream preserved the synthetic decision."
        else:
            assert store.read_memory() == "Original memory."
        assert len(ledger.calls) == dream.dream_calls
        assert all(r["stage"] == "dream" and r["model"] == "dream-model" for r in requests)
        assert all(r["generation"]["call"]["max_tokens"] == 700 for r in requests)
        tool_names = {t["function"]["name"] for t in requests[0]["tools"]}
        assert tool_names == {"read_file", "write_file", "edit_file", "apply_patch"}
        assert all("exec" not in {t["function"]["name"] for t in r.get("tools") or []}
                   for r in requests)
        await bot.run("ordinary answer", session_key="answer")
        assert requests[-1]["generation"]["call"]["max_tokens"] == 1500
        assert requests[-1]["model"] == "fake-pipeline-model"
    finally:
        await bot.aclose()


@pytest.mark.asyncio
async def test_dream_budget_stop_restores_answer_limits(tmp_path):
    """共享请求边界在 Dream 内停止时保留游标并恢复默认迭代数。"""
    ledger, requests = RunLedger(5), []
    provider = BudgetedProvider(DreamStepsProvider(), ledger, requests, capture_request_content=True)
    loop = AgentLoop(bus=MessageBus(), provider=provider, workspace=tmp_path, max_iterations=2)
    bot = Nanobot(loop)
    loop.context.memory.append_history("Pending synthetic decision.")
    try:
        with pytest.raises(BudgetLimitReached, match="total token budget reached"):
            await consolidate(loop, bot, "empty", ledger=ledger, dream_max_iterations=3)
        assert loop.max_iterations == loop.subagents.max_iterations == 2
        assert loop.context.memory.get_last_dream_cursor() == 0
        assert len(ledger.calls) == 1
    finally:
        await bot.aclose()


@pytest.mark.asyncio
async def test_control_stops_before_maintenance_when_sync_read_is_busy(tmp_path, monkeypatch):
    """证据轮已保存但同步未读到时，对照入口应停在维护之前。"""
    original_sync = ProjectRuntime.sync

    async def busy_read(_key):
        raise SessionOperationQueueFullError("evidence read busy")

    async def sync_with_backpressure(runtime, **kwargs):
        with monkeypatch.context() as patch:
            patch.setattr(runtime.bot.sessions, "get", busy_read)
            return await original_sync(runtime, **kwargs)

    monkeypatch.setattr(ProjectRuntime, "sync", sync_with_backpressure)
    report = await run_control(tmp_path / "run", groups=("N2",))
    group = report["groups"]["N2"]
    event, = group["events"]
    assert event["status"] == "failed" and "memory sync pending" in event["error"]
    assert "maintenance" not in event
    assert group["proposals"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("reviewed", [False, True])
async def test_control_runs_native_memory_paths_without_scoring_scripted_answers(tmp_path, reviewed):
    """每组均真正写原生长期记忆；首次问题不能看到后续修订。"""
    decisions = {str(step): {"approve": True, "fact_key": "storage", "allow_revision": step == 3}
                 for step in (0, 1, 3)} if reviewed else None
    result = await run_control(tmp_path / "run", review_inputs=decisions)
    for group in result["groups"].values():
        maintenance = [e["maintenance"] for e in group["events"] if "maintenance" in e]
        assert len(maintenance) == 3
        assert all(m["summary"] and m["dream_completed"]
                   and m["dream_cursor_after"] > m["dream_cursor_before"]
                   and m["native_memory"] for m in maintenance)
        assert "DuckDB" not in json.dumps(maintenance[0])
        assert "DuckDB" in maintenance[-1]["native_memory"]
        requests = [r for batch in group["requests"].values() for r in batch]
        assert any(r["stage"] == "dream" and r["messages"][-1]["role"] == "tool"
                   and "Successfully wrote" in r["messages"][-1]["content"] for r in requests)
    n2 = result["groups"]["N2"]
    assert len(n2["proposals"]) == 3
    assert n2["memory_count"] == (3 if reviewed else 0)
    assert len(n2["reviews"]) == (3 if reviewed else 0)
    assert {p["status"] for p in n2["proposals"]} == ({"approved"} if reviewed else {"pending"})
    assert all(value is None for value in result["quality"].values())


@pytest.mark.asyncio
async def test_native_compaction_excludes_only_persisted_m1_runtime_context(tmp_path):
    """压缩/Dream 排除 M1 注入，同时整理真实正文并保留原始会话。"""
    db = MemoryDB(tmp_path / "memory.sqlite")
    project = db.register(tmp_path / "project")
    db.bind("A-source", project)
    db.bind("A-query", project)
    m1_only = "存储决定：仅存在M1中的 M1_ONLY_MARKER。"
    user_text = "补充讨论存储需求 USER_BODY_KEEP_MARKER"
    db.record(
        "A-source",
        0,
        "user",
        m1_only,
        "2026-10-25T00:00:00Z",
        [Candidate("storage", "decision", m1_only, m1_only, "2026-10-25T00:00:00Z")],
        approved=True,
    )
    provider = ArchiveEchoProvider()
    runtime = ProjectRuntime(db, project, provider, extractor=lambda *_: [])
    try:
        assert runtime.bot.memory.read() == ""
        assert db.retrieve("A-query", user_text)[0]["text"] == m1_only

        await runtime.run("A-query", user_text)
        answer_requests = [r for r in provider.requests if r["phase"] == "answer"]
        assert any("M1_ONLY_MARKER" in json.dumps(r["messages"]) for r in answer_requests)
        original = runtime.loop.sessions.get_or_create("A-query")
        injected_user = next(message for message in original.messages if message["role"] == "user")
        assert isinstance(injected_user.get(RUNTIME_CONTEXT_HISTORY_META), dict)
        assert "M1_ONLY_MARKER" in injected_user["content"]
        assert "USER_BODY_KEEP_MARKER" in injected_user["content"]
        original_content = injected_user["content"]
        original_metadata = injected_user[RUNTIME_CONTEXT_HISTORY_META]

        # 与 N2 演练一致，仅卸载当前请求注入；已保存的原始用户消息保持不动。
        runtime._remove_context()
        try:
            maintenance = await consolidate(runtime.loop, runtime.bot, "A-query")
        finally:
            runtime._remove_context = runtime.bot.runtime.add_context_provider(runtime.context)

        compact_requests = [r for r in provider.requests if r["phase"] == "compact"]
        assert compact_requests
        assert "M1_ONLY_MARKER" not in json.dumps(compact_requests[-1]["messages"])
        assert "USER_BODY_KEEP_MARKER" in json.dumps(compact_requests[-1]["messages"])
        assert "M1_ONLY_MARKER" not in maintenance["summary"]
        assert "USER_BODY_KEEP_MARKER" in maintenance["summary"]
        assert maintenance["dream_completed"]
        dream_prompt = maintenance["dream_input"][0]
        assert "M1_ONLY_MARKER" not in dream_prompt
        assert "USER_BODY_KEEP_MARKER" in dream_prompt
        assert "M1_ONLY_MARKER" not in maintenance["native_memory"]
        assert "USER_BODY_KEEP_MARKER" in maintenance["native_memory"]

        saved = runtime.loop.sessions.get_or_create("A-query")
        saved_user = next(message for message in saved.messages if message["role"] == "user")
        assert saved_user["content"] == original_content
        assert saved_user[RUNTIME_CONTEXT_HISTORY_META] == original_metadata
    finally:
        await runtime.close()
        db.close()


@pytest.mark.asyncio
async def test_longitudinal_fixture_executes_and_scores_actual_n2_retrieval(tmp_path):
    """端到端重放独立题本，gold 只进入评分器，人工审核上界单独标记。"""
    fixture_path = Path(__file__).with_name("memory_longitudinal_dev.json")
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    decisions = {
        "a_sqlite": {"approve": True, "fact_key": "storage"},
        "b_postgres": {"approve": True, "fact_key": "storage"},
        "a_conflict": {"approve": True, "fact_key": "storage"},
        "a_revision": {"approve": True, "fact_key": "storage", "allow_revision": True},
    }

    result = await run_control(tmp_path / "longitudinal", fixture=fixture,
        review_inputs=decisions, review_label="oracle-upper-bound")
    n2 = result["groups"]["N2"]
    score = n2["longitudinal_score"]
    details = {item["id"]: item for item in score["details"]}

    assert result["conditions"]["review_label"] == "oracle-upper-bound"
    assert n2["sync"]["lost"] == n2["sync"]["duplicates"] == 0
    assert len(score["details"]) == 8
    assert score["retrieval"]["version_selection"] == {"correct": 5, "applicable": 6,
        "rate": 5 / 6}
    assert details["q_a_paraphrase"]["retrieved_sources"] == []
    assert details["q_a_conflict"]["evidence_behavior_correct"] is True
    assert details["q_missing"]["evidence_behavior_correct"] is True
    assert details["q_a_historical"]["retrieved_sources"] == ["a_sqlite"]
    assert details["q_b_isolated"]["retrieved_sources"] == ["b_postgres"]
    assert score["answers"]["qa_accuracy"]["rate"] is None
    assert score["candidate_review"]["proposal_status_counts"] == {"approved": 4, "pending": 1}
    assert n2["total_elapsed_seconds"] >= 0
    model_requests = [request for batch in n2["requests"].values() for request in batch]
    model_requests.extend(n2["extraction_requests"])
    assert all("gold_sources" not in json.dumps(request) for request in model_requests)


@pytest.mark.asyncio
async def test_n1_n2_share_historical_prompt_and_fake_provider_runs_all_phases(tmp_path):
    """历史约束在 N1/N2 同文发送；假 Provider 覆盖各真实原生调用阶段。"""
    fixture = json.loads(Path(__file__).with_name("memory_longitudinal_dev.json")
                         .read_text(encoding="utf-8"))
    decisions = {
        "a_sqlite": {"approve": True, "fact_key": "storage"},
        "b_postgres": {"approve": True, "fact_key": "storage"},
        "a_conflict": {"approve": True, "fact_key": "storage"},
        "a_revision": {"approve": True, "fact_key": "storage", "allow_revision": True},
    }
    result = await run_control(
        tmp_path / "provider-entry",
        fixture=fixture,
        review_inputs=decisions,
        review_label="single external host review condition",
        groups=("N1", "N2"),
        answer_provider=PipelineProvider(),
        extraction_provider=PipelineProvider(),
        max_total_tokens=100_000,
        capture_requests=True,
        dream_max_iterations=3,
    )

    assert "N2" in result["groups"], {
        "stop_reason": result["stop_reason"], "groups": list(result["groups"]),
    }
    n1 = result["groups"]["N1"]
    n2 = result["groups"]["N2"]
    assert result["conditions"]["dream_max_iterations"] == 3
    for group in (n1, n2):
        assert all(e["maintenance"]["dream_max_iterations"] == 3
                   for e in group["events"] if "maintenance" in e)
    n1_events = {event["id"]: event for event in n1["events"]}
    n2_events = {event["id"]: event for event in n2["events"]}
    historical_id = "q_a_historical"
    assert n1_events[historical_id]["sent_text"] == n2_events[historical_id]["sent_text"]
    sent_text = n1_events[historical_id]["sent_text"]
    assert "回答截至逻辑时点 T01" in sent_text
    assert "原问题：存储采用什么？" in sent_text
    assert "SQLite" not in sent_text
    for group in (n1, n2):
        requests = [request for batch in group["requests"].values() for request in batch]
        historical_requests = [request for request in requests
            if request["stage"] == "answer" and any(
                sent_text in str(message.get("content", ""))
                for message in request.get("messages", []))]
        assert historical_requests

    historical = n2_events[historical_id]
    assert historical["query"] == "存储采用什么？"
    assert historical["time_anchor"] == "a_sqlite"
    assert [row["source"] for row in historical["retrieval"]] == [
        n2["source_events"]["a_sqlite"]["source"]
    ]
    assert "retrieval" not in n1_events[historical_id]

    n2_stages = set(n2["usage"]["by_stage"])
    assert {"answer", "extraction", "compaction", "dream"} <= n2_stages
    assert n2["usage"]["total"]["calls"] > 0
    assert n2["usage"]["total"]["unknown_usage_calls"] == 0
    assert result["usage"]["total"]["total_tokens"] == (
        n1["usage"]["total"]["total_tokens"] + n2["usage"]["total"]["total_tokens"]
    )
    assert n2["proposals"] and n2["memory_count"] == 4
    all_model_requests = [request for group in (n1, n2)
        for batch in group["requests"].values() for request in batch]
    all_model_requests.extend(n2["extraction_requests"])
    assert all("gold_sources" not in json.dumps(request) for request in all_model_requests)


@pytest.mark.asyncio
async def test_shared_token_budget_stops_before_next_phase_and_keeps_partial_report(tmp_path):
    """一个批次上限跨回答与抽取生效，超限后保留来源和已完成事件。"""
    fixture = json.loads(Path(__file__).with_name("memory_longitudinal_dev.json")
                         .read_text(encoding="utf-8"))
    result = await run_control(
        tmp_path / "budget-stop",
        fixture=fixture,
        groups=("N2",),
        answer_provider=PipelineProvider(),
        extraction_provider=PipelineProvider(),
        max_total_tokens=15,
        capture_requests=True,
    )

    assert "N2" in result["groups"], {
        "stop_reason": result["stop_reason"], "groups": list(result["groups"]),
    }
    n2 = result["groups"]["N2"]
    assert result["stop_reason"] == "total token budget reached: 20/15"
    assert n2["status"] == "stopped"
    assert n2["events"]
    assert n2["events"][0]["status"] == "stopped"
    assert n2["sync"]["per_input"][0]["count"] == 1
    assert n2["usage"]["total"]["total_tokens"] == 20
    assert {"answer", "extraction"} <= set(n2["usage"]["by_stage"])
    assert (tmp_path / "budget-stop" / "control.json").is_file()


@pytest.mark.asyncio
async def test_provider_ledger_records_extraction_response_and_bounded_candidate():
    """抽取记录保留真实终止/用量/参数，并将合成候选限制在固定长度。"""
    class DiagnosticProvider(LLMProvider):
        """返回可复现的合成诊断响应。"""

        def __init__(self):
            super().__init__(provider_name="diagnostic")
            self.generation = GenerationSettings(
                temperature=0, max_tokens=1500, reasoning_effort="none",
            )

        def get_default_model(self):
            return "diagnostic-model"

        async def chat(self, messages, tools=None, **kwargs):
            return LLMResponse(
                content="x" * (MAX_CAPTURED_EXTRACTION_RESPONSE_CHARS + 10),
                tool_calls=[ToolCallRequest("call-1", "unused", {})],
                finish_reason="length",
                usage=LLMUsage.reported(input_tokens=2, output_tokens=1500),
            )

    ledger = RunLedger(max_total_tokens=10_000)
    calls = []
    provider = DiagnosticProvider()
    recorded = BudgetedProvider(
        provider, ledger, calls, capture_request_content=False,
        capture_extraction_response=True,
    )
    with ledger.stage("extraction"):
        await recorded.chat(
            messages=[], model="diagnostic-model", max_tokens=1500,
            temperature=0, reasoning_effort=None,
        )

    row = calls[0]
    assert row["finish_reason"] == "length"
    assert row["output_tokens"] == 1500
    assert row["tool_call_count"] == 1
    assert row["response_content"] == "x" * MAX_CAPTURED_EXTRACTION_RESPONSE_CHARS
    assert row["response_content_truncated"] is True
    assert row["generation"]["call"] == {
        "model": "diagnostic-model", "max_tokens": 1500,
        "temperature": 0, "reasoning_effort": None,
    }
    assert row["generation"]["provider_preset"]["reasoning_effort"] == "none"
    assert ledger.calls[0]["finish_reason"] == "length"
    assert ledger.calls[0]["output_tokens"] == 1500

    class FailedProvider(DiagnosticProvider):
        """模拟可达的 Provider 网络异常路径。"""

        async def chat(self, messages, tools=None, **kwargs):
            raise ConnectionError("synthetic connection failure")

    failed_ledger = RunLedger(max_total_tokens=10_000)
    failed_calls = []
    failed = BudgetedProvider(
        FailedProvider(), failed_ledger, failed_calls,
        capture_request_content=False,
    )
    with failed_ledger.stage("extraction"), pytest.raises(
        ConnectionError, match="synthetic connection failure",
    ):
        await failed.chat(
            messages=[], model="diagnostic-model", max_tokens=1500,
            temperature=0, reasoning_effort=None,
        )
    assert failed_calls[0]["usage"] is None
    assert failed_calls[0]["output_tokens"] is None
    assert failed_calls[0]["error"] == "ConnectionError: synthetic connection failure"
    assert failed_ledger.summary()["total"]["total_tokens"] is None
    assert failed_ledger.summary()["unknown_usage_calls"] == 1
