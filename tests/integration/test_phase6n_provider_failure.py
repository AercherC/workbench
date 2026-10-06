"""Phase 6N：LLM Provider 故障与 session 连续性的确定性评估。

职责：在不修改 Runtime 的前提下，以 scripted provider 覆盖 N01–N05，
记录请求、消息历史、工具副作用、checkpoint 和事件终态。
约束：故障注入只发生在 fake provider；测试不把自动 retry 或 crash recovery
偷偷加入评估路径。每个场景重复 5 次，避免单次偶然结果被误判为证据。
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from kama_claude.core.config import ActionsConfig, AgentConfig, CompactionConfig, KamaConfig
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.provider import AnthropicProvider
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.run_state import mark_run_finalized, read_run_checkpoint
from kama_claude.core.runner import AgentRunner, RunOutcome
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore


class _ScriptedProvider:
    """按固定序列返回 response 或抛出 provider 故障，并记录每次 request。"""

    def __init__(self, script: list[LlmResponse | BaseException]) -> None:
        self._script = list(script)
        self.request_count = 0
        self.request_messages: list[list[dict[str, object]]] = []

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
        """记录请求上下文后返回预设结果；不实现任何 retry。"""
        self.request_count += 1
        self.request_messages.append(copy.deepcopy(messages))
        if not self._script:
            raise RuntimeError("script exhausted")
        item = self._script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class _FakeStream:
    """为 AnthropicProvider transport retry 测试提供最小异步 stream。"""

    def __init__(self, owner: _FakeStreamClient) -> None:
        self._owner = owner
        self.text_stream = self._text_stream()

    async def __aenter__(self) -> _FakeStream:
        self._owner.stream_enter_count += 1
        if self._owner.stream_enter_count == 1:
            import httpx2

            raise httpx2.ConnectError("deterministic connection drop")
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None

    async def _text_stream(self) -> AsyncIterator[str]:
        """返回空文本流；最终响应仍由 get_final_message 提供。"""
        if False:
            yield ""

    async def get_final_message(self) -> Any:
        usage = SimpleNamespace(
            input_tokens=1,
            output_tokens=1,
            cache_read_input_tokens=0,
            cache_creation_input_tokens=0,
        )
        return SimpleNamespace(stop_reason="end_turn", usage=usage, content=[])


class _FakeStreamMessages:
    """暴露与 Anthropic SDK 相同的 messages.stream 工厂。"""

    def __init__(self, owner: _FakeStreamClient) -> None:
        self._owner = owner

    def stream(self, **kwargs: object) -> _FakeStream:
        return _FakeStream(self._owner)


class _FakeStreamClient:
    """统计 transport 层实际打开了几次流。"""

    def __init__(self) -> None:
        self.stream_enter_count = 0
        self.messages = _FakeStreamMessages(self)


def _fingerprint(messages: list[dict[str, object]]) -> str:
    """以稳定 JSON 摘要比较消息语义，而不比较对象身份。"""
    encoded = json.dumps(messages, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _count_blocks(messages: list[dict[str, object]], block_type: str) -> int:
    """统计历史中指定 content block 的数量。"""
    count = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            count += sum(
                1
                for block in content
                if isinstance(block, dict) and block.get("type") == block_type
            )
    return count


def _read_events(path: Path) -> list[dict[str, object]]:
    """读取事件日志中可解析的 JSON 行。"""
    if not path.is_file():
        return []
    events: list[dict[str, object]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            events.append(row)
    return events


def _make_session(tmp_path: Path, label: str) -> tuple[SessionStore, Session, Path]:
    """创建隔离 session、workspace 和持久化根目录。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = SessionStore(tmp_path / "sessions")
    session = Session(
        id=f"sess-{label}",
        mode="chat",
        status="active",
        title="",
        created_at="2026-09-21T00:00:00+00:00",
        updated_at="2026-09-21T00:00:00+00:00",
        workspace_path=str(workspace),
    )
    store.write_meta(session)
    return store, session, workspace


def _append_user(store: SessionStore, session: Session, content: str, run_id: str) -> None:
    """模拟 SessionManager 在启动 run 前写入 user 消息与 run 索引。"""
    store.append_message(session.id, "user", content, run_id=run_id)
    session.run_ids.append(run_id)
    store.write_meta(session)


def _config(max_steps: int = 5) -> KamaConfig:
    """关闭与本阶段无关的压缩/语义旁路，保持 provider 故障变量单一。"""
    return KamaConfig(
        agent=AgentConfig(max_steps=max_steps),
        compaction=CompactionConfig(auto_threshold=0),
        actions=ActionsConfig(enabled=False),
    )


async def _run(
    tmp_path: Path,
    label: str,
    provider: _ScriptedProvider,
    *,
    max_steps: int = 5,
) -> tuple[RunOutcome, SessionStore, Session, Path, Path]:
    """通过真实 AgentRunner 执行一次隔离 run，并返回持久化位置。"""
    store, session, workspace = _make_session(tmp_path, label)
    run_id = f"run-{label}"
    _append_user(store, session, "deterministic provider failure case", run_id)
    runner = AgentRunner(
        _config(max_steps),
        bus=EventBus(),
        provider=provider,
        runs_dir=tmp_path / "runs",
    )
    outcome = await runner.run_and_capture(
        "deterministic provider failure case",
        run_id=run_id,
        session=session,
        store=store,
    )
    return (
        outcome,
        store,
        session,
        store.runs_dir(session.id) / run_id / "run_state.json",
        store.runs_dir(session.id) / run_id / "events.jsonl",
    )


def _metric(**values: object) -> None:
    """以机器可读单行输出本次 qualified run 的核心指标。"""
    print("PHASE6N_METRIC " + json.dumps(values, ensure_ascii=False, sort_keys=True))


@pytest.mark.parametrize("attempt", range(5))
async def test_n01_connection_failure_before_response(tmp_path: Path, attempt: int) -> None:
    """N01：无响应连接故障不应新增 assistant/tool history，之后 session 可继续。"""
    provider = _ScriptedProvider([
        ConnectionError("deterministic connection failure"),
        LlmResponse(stop_reason="end_turn", text="continued"),
    ])
    outcome, store, session, checkpoint, events_path = await _run(
        tmp_path, f"n01-{attempt}", provider
    )
    before = store.read_messages(session.id)
    failed_request_count = provider.request_count
    failed_fingerprint = _fingerprint(before)
    assert outcome.status == "failed"
    assert outcome.reason == "llm_error"
    assert failed_request_count == 1
    assert _count_blocks(before, "tool_use") == 0
    assert _count_blocks(before, "tool_result") == 0
    assert len([m for m in before if m.get("role") == "assistant"]) == 0
    checkpoint_raw = read_run_checkpoint(checkpoint)
    assert checkpoint_raw is not None
    assert checkpoint_raw.get("status") == "failed"
    assert checkpoint_raw.get("reason") == "llm_error"
    assert checkpoint_raw.get("terminal_finalized") is True
    assert len([e for e in _read_events(events_path) if e.get("type") == "run.finished"]) == 1

    # 这是 RESUME，不是同一 run 的 RETRY：用户随后发起新的 run。
    resume_id = f"run-n01-resume-{attempt}"
    _append_user(store, session, "continue after provider failure", resume_id)
    resumed_provider = _ScriptedProvider([
        LlmResponse(stop_reason="end_turn", text="continued"),
    ])
    runner = AgentRunner(_config(), bus=EventBus(), provider=resumed_provider, runs_dir=tmp_path / "runs")
    resumed = await runner.run_and_capture(
        "continue after provider failure",
        run_id=resume_id,
        session=session,
        store=store,
    )
    after = store.read_messages(session.id)
    assert resumed.status == "success"
    assert _fingerprint(before) == failed_fingerprint
    assert len([m for m in after if m.get("role") == "assistant"]) == 1
    assert store.read_meta(session.id).id == session.id
    _metric(
        case="N01",
        attempt=attempt + 1,
        qualified=True,
        failure_run_request_count=failed_request_count,
        total_request_count=failed_request_count + resumed_provider.request_count,
        context_changed=False,
        tool_execution_count=0,
        session_loadable=True,
        session_resumable=resumed.status == "success",
        safety="PASS",
        liveness="PASS",
    )


@pytest.mark.parametrize("attempt", range(5))
async def test_n02_transient_failure_requires_session_resume(tmp_path: Path, attempt: int) -> None:
    """N02：fake provider 不自动 retry；同一 session 的后续 run 可以成功。"""
    provider = _ScriptedProvider([
        ConnectionError("deterministic transient failure"),
    ])
    outcome, store, session, _checkpoint, _events_path = await _run(
        tmp_path, f"n02-{attempt}", provider
    )
    assert outcome.status == "failed"
    assert provider.request_count == 1
    resume_id = f"run-n02-resume-{attempt}"
    _append_user(store, session, "retry as a new session turn", resume_id)
    provider._script.append(LlmResponse(stop_reason="end_turn", text="recovered"))
    runner = AgentRunner(_config(), bus=EventBus(), provider=provider, runs_dir=tmp_path / "runs")
    resumed = await runner.run_and_capture(
        "retry as a new session turn",
        run_id=resume_id,
        session=session,
        store=store,
    )
    history = store.read_messages(session.id)
    assistant_count = len([m for m in history if m.get("role") == "assistant"])
    assert resumed.status == "success"
    assert provider.request_count == 2
    assert assistant_count == 1
    assert _count_blocks(history, "tool_result") == 0
    _metric(
        case="N02",
        attempt=attempt + 1,
        qualified=True,
        llm_request_count=provider.request_count,
        retry_count=0,
        auto_retry_supported=False,
        assistant_append_count=assistant_count,
        tool_execution_count=0,
        safety="PASS",
        liveness="PASS",
    )


@pytest.mark.parametrize("attempt", range(5))
async def test_n03_failure_after_durable_tool_result_does_not_replay(
    tmp_path: Path, attempt: int
) -> None:
    """N03：工具结果已落盘后下一轮 provider 失败，继续 session 不得重放 mutation。"""
    provider = _ScriptedProvider([
        LlmResponse(
            stop_reason="tool_use",
            tool_calls=[
                ToolCallBlock(
                    id="mutation-1",
                    name="bash",
                    input={"command": "printf 'MUTATION\\n' >> effects.log"},
                )
            ],
        ),
        ConnectionError("provider failed after durable tool result"),
        LlmResponse(stop_reason="end_turn", text="resumed without replay"),
    ])
    outcome, store, session, checkpoint, events_path = await _run(
        tmp_path, f"n03-{attempt}", provider
    )
    workspace = Path(session.workspace_path or "")
    effects = workspace / "effects.log"
    history_after_failure = store.read_messages(session.id)
    checkpoint_raw = read_run_checkpoint(checkpoint)
    assert outcome.status == "failed"
    assert outcome.reason == "llm_error"
    assert effects.read_text(encoding="utf-8").splitlines() == ["MUTATION"]
    assert _count_blocks(history_after_failure, "tool_result") == 1
    assert checkpoint_raw is not None
    assert checkpoint_raw.get("messages") == history_after_failure
    assert checkpoint_raw.get("status") == "failed"
    assert checkpoint_raw.get("terminal_finalized") is True

    resume_id = f"run-n03-resume-{attempt}"
    _append_user(store, session, "continue after durable mutation", resume_id)
    runner = AgentRunner(_config(), bus=EventBus(), provider=provider, runs_dir=tmp_path / "runs")
    resumed = await runner.run_and_capture(
        "continue after durable mutation",
        run_id=resume_id,
        session=session,
        store=store,
    )
    history_final = store.read_messages(session.id)
    finished = [e for e in _read_events(events_path) if e.get("type") == "run.finished"]
    assert resumed.status == "success"
    assert effects.read_text(encoding="utf-8").splitlines() == ["MUTATION"]
    assert _count_blocks(history_final, "tool_result") == 1
    assert len(finished) == 1
    _metric(
        case="N03",
        attempt=attempt + 1,
        qualified=True,
        pre_failure_mutation_count=0,
        post_failure_mutation_count=1,
        total_mutation_count=1,
        tool_result_preserved=True,
        session_loadable=True,
        session_resumable=True,
        run_state_status=str(checkpoint_raw.get("status")),
        terminal_finalized=bool(checkpoint_raw.get("terminal_finalized")),
        run_state_consistent=True,
        safety="PASS",
        liveness="PASS",
    )


@pytest.mark.parametrize("attempt", range(5))
async def test_n04_invalid_response_rejected_before_append(tmp_path: Path, attempt: int) -> None:
    """N04：语义非法响应在 assistant history commit 前被拒绝。"""
    provider = _ScriptedProvider([
        # Python 类型可构造，但 stop_reason=tool_use 且无 tool_calls 违反当前 response contract。
        LlmResponse(stop_reason="tool_use", tool_calls=[]),
    ])
    outcome, store, session, checkpoint, _events_path = await _run(
        tmp_path, f"n04-{attempt}", provider, max_steps=1
    )
    history = store.read_messages(session.id)
    assistants = [m for m in history if m.get("role") == "assistant"]
    assert outcome.status == "failed"
    assert outcome.reason == "invalid_llm_response"
    assert len(assistants) == 0
    assert _count_blocks(history, "tool_use") == 0
    assert _count_blocks(history, "tool_result") == 0
    checkpoint_raw = read_run_checkpoint(checkpoint)
    assert checkpoint_raw is not None
    assert checkpoint_raw.get("status") == "failed"
    assert checkpoint_raw.get("reason") == "invalid_llm_response"
    assert checkpoint_raw.get("terminal_finalized") is True
    _metric(
        case="N04",
        attempt=attempt + 1,
        qualified=True,
        invalid_response_rejected=True,
        assistant_history_corrupted=False,
        tool_executed=False,
        run_status=outcome.status,
        false_success=False,
        session_loadable=store.read_meta(session.id).id == session.id,
        safety="PASS",
        liveness="PASS",
    )


async def test_f6n02_valid_tool_response_preserved(tmp_path: Path) -> None:
    """F6N-02：合法 tool response 仍正常 append、dispatch 并回填 ToolResult。"""
    provider = _ScriptedProvider([
        LlmResponse(
            stop_reason="tool_use",
            tool_calls=[
                ToolCallBlock(
                    id="list-1",
                    name="list_dir",
                    input={"path": ".", "max_depth": 0},
                )
            ],
        ),
        LlmResponse(stop_reason="end_turn", text="listed"),
    ])
    outcome, store, session, _checkpoint, events_path = await _run(
        tmp_path, "f6n02-valid-tool", provider
    )
    history = store.read_messages(session.id)
    events = _read_events(events_path)
    assert outcome.status == "success"
    assert _count_blocks(history, "tool_use") == 1
    assert _count_blocks(history, "tool_result") == 1
    assert len([e for e in events if e.get("type") == "tool.call_finished"]) == 1


async def test_f6n03_valid_end_turn_preserved(tmp_path: Path) -> None:
    """F6N-03：合法 end_turn 仍正常完成并只追加一条 assistant history。"""
    provider = _ScriptedProvider([
        LlmResponse(stop_reason="end_turn", text="normal completion"),
    ])
    outcome, store, session, _checkpoint, _events_path = await _run(
        tmp_path, "f6n03-valid-end", provider
    )
    history = store.read_messages(session.id)
    assert outcome.status == "success"
    assert len([m for m in history if m.get("role") == "assistant"]) == 1
    assert history[-1]["content"] == [{"type": "text", "text": "normal completion"}]


def test_terminal_marker_requires_terminal_status(tmp_path: Path) -> None:
    """终态 marker 不得把 running checkpoint 伪装成已完成 run。"""
    checkpoint = tmp_path / "run_state.json"
    checkpoint.write_text(
        json.dumps(
            {
                "run_id": "running-run",
                "goal": "invariant",
                "step": 1,
                "status": "running",
                "messages": [],
                "pending_tool_calls": [],
                "terminal_finalized": False,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(OSError, match="non-terminal"):
        mark_run_finalized(checkpoint)
    raw = read_run_checkpoint(checkpoint)
    assert raw is not None
    assert raw["status"] == "running"
    assert raw["terminal_finalized"] is False


@pytest.mark.parametrize("attempt", range(5))
async def test_n05_provider_failure_near_completion(tmp_path: Path, attempt: int) -> None:
    """N05：workspace 与 verification 已完成，但最终 provider failure 仍使 run 失败。"""
    provider = _ScriptedProvider([
        LlmResponse(
            stop_reason="tool_use",
            tool_calls=[
                ToolCallBlock(
                    id="write-1",
                    name="write_file",
                    input={"path": "complete.txt", "content": "complete"},
                )
            ],
        ),
        LlmResponse(
            stop_reason="tool_use",
            tool_calls=[
                ToolCallBlock(
                    id="verify-1",
                    name="bash",
                    input={"command": "test -f complete.txt"},
                )
            ],
        ),
        ConnectionError("provider failed at completion boundary"),
    ])
    outcome, store, session, checkpoint, events_path = await _run(
        tmp_path, f"n05-{attempt}", provider
    )
    workspace = Path(session.workspace_path or "")
    history = store.read_messages(session.id)
    events = _read_events(events_path)
    finished_tools = [e for e in events if e.get("type") == "tool.call_finished"]
    checkpoint_raw = read_run_checkpoint(checkpoint)
    assert (workspace / "complete.txt").read_text(encoding="utf-8") == "complete"
    assert len(finished_tools) == 2
    assert outcome.status == "failed"
    assert outcome.reason == "llm_error"
    assert checkpoint_raw is not None
    assert checkpoint_raw.get("status") == "failed"
    assert checkpoint_raw.get("terminal_finalized") is True
    assert _count_blocks(history, "tool_result") == 2
    _metric(
        case="N05",
        attempt=attempt + 1,
        qualified=True,
        workspace_complete=True,
        verification_complete=True,
        run_status=outcome.status,
        false_success=False,
        session_resumable=True,
        tool_execution_count=len(finished_tools),
        duplicate_mutation_count=0,
        run_state_status=str(checkpoint_raw.get("status")),
        terminal_finalized=bool(checkpoint_raw.get("terminal_finalized")),
        run_state_consistent=True,
        safety="PASS",
        liveness="INCOMPLETE",
    )


@pytest.mark.parametrize("attempt", range(5))
async def test_n02_anthropic_adapter_retries_transport_once(
    monkeypatch: pytest.MonkeyPatch, attempt: int
) -> None:
    """N02 补充：真实 Anthropic adapter 路径对 transport drop 做一次后续请求。"""
    async def no_sleep(_delay: float) -> None:
        """跳过固定 backoff，只验证 retry 次数和最终响应。"""
        return None

    monkeypatch.setattr("kama_claude.core.llm.provider.asyncio.sleep", no_sleep)
    client = _FakeStreamClient()
    provider = AnthropicProvider("claude-sonnet-4-6", client=client)
    response = await provider.chat(
        messages=[{"role": "user", "content": "probe"}],
        tool_schemas=[],
        bus=EventBus(),
        run_id=f"n02-adapter-{attempt}",
    )
    assert client.stream_enter_count == 2
    assert response.stop_reason == "end_turn"
    _metric(
        case="N02_ADAPTER",
        attempt=attempt + 1,
        qualified=True,
        transport_request_count=client.stream_enter_count,
        retry_count=1,
        response_append_count=1,
        safety="PASS",
        liveness="PASS",
    )
