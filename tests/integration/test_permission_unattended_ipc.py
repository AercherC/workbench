"""真实 Core IPC 下的 unattended permission profile 集成测试。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from tests.integration.test_runtime_recovery_e2e import (
    _close_writer,
    _start_daemon,
    _stop_daemon,
    _wait_for_finished,
)


async def _send_recv_result(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    method: str,
    params: dict[str, object],
    req_id: str,
) -> dict[str, object]:
    """在事件流与 RPC 共享连接时，只取匹配 request id 的响应。"""
    writer.write(
        (
            json.dumps(
                {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
            )
            + "\n"
        ).encode()
    )
    await writer.drain()
    while True:
        message = json.loads(await asyncio.wait_for(reader.readline(), timeout=5.0))
        if message.get("id") == req_id:
            return message


async def test_agent_run_unattended_profile_executes_without_permission_event(
    free_port: int,
    daemon_sessions_dir: Path,
    tmp_path: Path,
) -> None:
    """真实 agent.run 在 profile 注入后执行 write_file，且不产生 unresolved ASK。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    proc = await _start_daemon(free_port, daemon_sessions_dir)
    writer: asyncio.StreamWriter | None = None
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", free_port)
        subscribed = await _send_recv_result(
            reader,
            writer,
            "event.subscribe",
            {"topics": ["run.*", "tool.*", "permission.*"], "scope": "global"},
            req_id="subscribe",
        )
        assert "result" in subscribed, subscribed

        started = await _send_recv_result(
            reader,
            writer,
            "agent.run",
            {
                "goal": "write the recovery marker",
                "workspace_path": str(workspace),
                "permission_mode": "full_access",
                "permission_interaction": "unattended",
            },
            req_id="run",
        )
        assert "result" in started, started
        run_id = str(started["result"]["run_id"])
        deadline = asyncio.get_running_loop().time() + 10.0
        events_path: Path | None = None
        while asyncio.get_running_loop().time() < deadline:
            events_path = next(
                daemon_sessions_dir.glob(f"*/runs/{run_id}/events.jsonl"),
                None,
            )
            if events_path is not None:
                break
            await asyncio.sleep(0.05)
        assert events_path is not None, f"events.jsonl not created for run {run_id}"
        events = await _wait_for_finished(events_path)

        assert (workspace / "recovery-marker.txt").read_text(encoding="utf-8") == "executed"
        assert [event for event in events if event.get("type") == "permission.requested"] == []
        assert [
            event
            for event in events
            if event.get("type") == "tool.call_finished"
            and event.get("tool_name") == "write_file"
        ]

        session_id = events_path.parents[2].name
        pending = await _send_recv_result(
            reader,
            writer,
            "permission.pending",
            {"session_id": session_id},
            req_id="pending",
        )
        assert pending["result"]["pending"] == []
    finally:
        if writer is not None:
            await _close_writer(writer)
        await _stop_daemon(proc)
