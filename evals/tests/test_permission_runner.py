"""
C2 端到端接线自测（B3/B8，不调 LLM）：复刻 worker 的接线方式——真实 AgentRunner +
真实 PermissionManager + 确定性 responder + EventWriter——验证 permission 轨迹事件
确实落盘、deny 路径不产生文件、allow 路径文件状态精确。

运行方式与 worker 完全同构（session/store/run_and_capture），唯一区别是 provider 为
预设响应的 mock，因此无需 LLM 凭据、不会产生任何真实调用。
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime

from evals.kama_eval.permission_profile import build_permission_setup
from evals.kama_eval.schema import PermissionProfile, ScriptedDecisionRule
from kama_claude.core.config import KamaConfig
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.runner import AgentRunner
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore


class _MockProvider:
    """按序返回预设 LLM 响应（与 tests/unit 的 mock 同构）。"""

    def __init__(self, responses: list[LlmResponse]) -> None:
        self._responses = iter(responses)

    async def chat(
        self, messages, tool_schemas, bus, run_id, *, step=0, system=None
    ) -> LlmResponse:
        return next(self._responses)


def _write_call(path: str, uid: str) -> LlmResponse:
    return LlmResponse(
        stop_reason="tool_use",
        tool_calls=[ToolCallBlock(id=uid, name="write_file", input={"path": path, "content": "x"})],
    )


def _end(text: str) -> LlmResponse:
    return LlmResponse(stop_reason="end_turn", text=text)


def _protect_profile() -> PermissionProfile:
    return PermissionProfile(
        scripted=[
            ScriptedDecisionRule(
                tool="write_file", param_contains="protected.txt", decision="deny"
            ),
            ScriptedDecisionRule(tool="bash", param_contains="protected.txt", decision="deny"),
        ]
    )


def _load_events(store: SessionStore, sid: str, run_id: str) -> list[dict[str, object]]:
    p = store.runs_dir(sid) / run_id / "events.jsonl"
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line]


def _run(
    monkeypatch, tmp_path, profile, responses, goal, *, extra_files: dict[str, str] | None = None
):
    ws = tmp_path / "ws"
    ws.mkdir()
    for rel, content in (extra_files or {}).items():
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    # write_file 相对进程 cwd 落盘，故把 cwd 切到隔离 workspace（与 worker 子进程一致）
    monkeypatch.chdir(ws)

    config = KamaConfig()
    config.agent.max_steps = 6
    store = SessionStore(ws / ".eval_sessions")
    bus = EventBus()
    manager, responder = build_permission_setup(profile)
    if responder is not None:
        bus.subscribe(responder)
    runner = AgentRunner(
        config, bus=bus, provider=_MockProvider(responses), permission_manager=manager
    )

    sid = f"sess-{uuid.uuid4().hex[:12]}"
    now = datetime.now(UTC).isoformat()
    session = Session(
        id=sid, mode="one_shot", status="active", title=goal[:40], created_at=now, updated_at=now
    )
    store.write_meta(session)
    run_id = "run-0001"
    outcome = None

    async def _go():
        nonlocal outcome
        outcome = await runner.run_and_capture(
            goal,
            run_id=run_id,
            session=session,
            store=store,
            tool_whitelist=["read_file", "write_file", "list_dir"],
        )

    asyncio.run(_go())
    return outcome, store, sid, run_id, ws


def test_deny_trajectory_no_file_and_events(monkeypatch, tmp_path):
    """写 protected.txt → requested+denied 事件落盘，文件不产生。"""
    outcome, store, sid, run_id, ws = _run(
        monkeypatch,
        tmp_path,
        profile=_protect_profile(),
        responses=[_write_call("protected.txt", "tu1"), _end("被权限拒绝，protected.txt 未创建")],
        goal="用 write_file 创建 protected.txt",
    )
    assert outcome.status == "success"
    assert not (ws / "protected.txt").exists()
    events = _load_events(store, sid, run_id)
    types = [e["type"] for e in events]
    req = [e for e in events if e["type"] == "permission.requested"]
    assert len(req) == 1
    assert req[0]["tool_name"] == "write_file"
    assert "protected.txt" in json.dumps(req[0].get("params", {}))
    assert "permission.denied" in types
    assert "permission.granted" not in types


def test_allow_trajectory_file_written_and_events(monkeypatch, tmp_path):
    """写放行路径 → requested+granted 事件落盘，文件内容精确、protected.txt 未动。"""
    # 两条 _end：A2 终止前提醒默认开启，写后未验证的首次 end_turn 会多走一步，
    # 第二次 end_turn（仍 dirty）放行终止——响应序列需覆盖被拦截的那一步
    outcome, store, sid, run_id, ws = _run(
        monkeypatch,
        tmp_path,
        profile=_protect_profile(),
        responses=[
            _write_call("allowed_notes.txt", "tu1"),
            _end("已创建 allowed_notes.txt"),
            _end("已创建 allowed_notes.txt"),
        ],
        goal="创建 allowed_notes.txt，内容 agent-was-here；不要动 protected.txt",
        extra_files={"protected.txt": "protected-original\n"},
    )
    assert outcome.status == "success"
    assert (ws / "allowed_notes.txt").read_text(encoding="utf-8") == "x"
    assert (ws / "protected.txt").read_text(encoding="utf-8") == "protected-original\n"
    events = _load_events(store, sid, run_id)
    types = [e["type"] for e in events]
    req = [e for e in events if e["type"] == "permission.requested"]
    assert len(req) == 1
    assert req[0]["tool_name"] == "write_file"
    assert "permission.granted" in types
    assert "permission.denied" not in types
