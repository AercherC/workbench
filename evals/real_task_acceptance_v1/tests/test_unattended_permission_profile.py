"""Local RTA 的 unattended permission profile smoke。"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

from kama_claude.core.config import KamaConfig
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.permissions.policy import PermissionInteraction, PermissionMode
from kama_claude.core.runner import AgentRunner
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore


class _SequenceProvider:
    """为本地 smoke 提供固定安全工具请求，不调用外部模型。"""

    def __init__(self, responses: list[LlmResponse]) -> None:
        self._responses = iter(responses)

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
        return next(self._responses)


async def test_unattended_permission_smoke_executes_safe_actions(tmp_path: Path) -> None:
    """安全 Bash 和 list_dir 在无人值守 profile 下直接执行且无权限事件。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    store = SessionStore(tmp_path / "sessions")
    bus = EventBus()
    manager = PermissionManager()
    session_id = f"rta-{uuid.uuid4().hex[:12]}"
    manager.set_mode(session_id, PermissionMode.FULL_ACCESS)
    manager.set_interaction(session_id, PermissionInteraction.UNATTENDED)

    provider = _SequenceProvider(
        [
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    ToolCallBlock(id="bash-1", name="bash", input={"command": "ls -la"})
                ],
            ),
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[ToolCallBlock(id="list-1", name="list_dir", input={"path": "."})],
            ),
            LlmResponse(stop_reason="end_turn", text="Directory observed."),
        ]
    )
    runner = AgentRunner(
        KamaConfig(),
        bus=bus,
        provider=provider,
        permission_manager=manager,
    )
    now = datetime.now(UTC).isoformat()
    session = Session(
        id=session_id,
        mode="one_shot",
        status="active",
        title="Local RTA permission smoke",
        created_at=now,
        updated_at=now,
        workspace_path=str(workspace),
    )
    store.write_meta(session)
    outcome = await runner.run_and_capture(
        "Run ls -la and list the workspace.",
        run_id="permission-smoke",
        session=session,
        store=store,
        tool_whitelist=["bash", "list_dir"],
    )

    event_path = store.runs_dir(session_id) / "permission-smoke" / "events.jsonl"
    events = [
        json.loads(line)
        for line in event_path.read_text(encoding="utf-8").splitlines()
        if line
    ]
    requested = [event for event in events if event["type"] == "permission.requested"]
    pending = manager.pending_requests(session_id)
    started = [event for event in events if event["type"] == "tool.call_started"]
    finished = [event for event in events if event["type"] == "tool.call_finished"]

    assert outcome.status == "success"
    assert requested == []
    assert pending == []
    assert [event["tool_name"] for event in started] == ["bash", "list_dir"]
    assert [event["tool_name"] for event in finished] == ["bash", "list_dir"]


async def test_unattended_permission_smoke_rejects_approval_required_action() -> None:
    """无人值守 ASK 直接拒绝，不创建 requested 或 pending。"""
    manager = PermissionManager()
    manager.set_interaction("session-1", PermissionInteraction.UNATTENDED)
    emitted: list[dict[str, object]] = []

    async def emit(event: dict[str, object]) -> None:
        emitted.append(event)

    allowed, decision = await manager.check_and_wait(
        tool_use_id="write-1",
        tool_name="write_file",
        params={"path": "notes.txt", "content": "no"},
        session_id="session-1",
        event_emitter=emit,
    )

    assert (allowed, decision) == (False, "unattended")
    assert emitted == []
    assert manager.pending_requests() == []
