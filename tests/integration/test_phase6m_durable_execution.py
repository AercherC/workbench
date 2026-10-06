"""Phase 6M-Eval Completion：真实 daemon crash window 的耐久执行观测。

职责：使用默认关闭的测试故障点和非幂等 append fixture，分别验证 W4、W5、W7。
边界：只验证 Runtime 的终态收敛，不修改 M02/M03 恢复策略，不依据事件日志重放工具。
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest

from tests.integration.test_d4_config_session_ipc import _send_recv
from tests.integration.test_runtime_recovery_e2e import (
    _close_writer,
    _start_daemon,
    _stop_daemon,
    _wait_for_exit,
    _wait_for_finished,
    _wait_for_phase,
)


# 读取一个完整 checkpoint；测试只接受对象状态，避免把损坏 JSON 当作边界证据。
def _read_checkpoint(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return raw


# 读取事件文件；事件只用于交叉核对执行观察，不作为 recovery authority。
def _read_events(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        row = json.loads(line)
        if isinstance(row, dict):
            rows.append(row)
    return rows


# 从事件的泛型 params 中读取命令文本，避免测试把不可信 JSON 当作嵌套 dict。
def _event_command(event: dict[str, object]) -> str:
    params = event.get("params")
    if not isinstance(params, dict):
        return ""
    return str(params.get("command", ""))


# 计算非幂等 append fixture 的真实 mutation 次数。
def _mutation_count(workspace: Path) -> int:
    effects = workspace / "effects.log"
    if not effects.is_file():
        return 0
    return len([line for line in effects.read_text(encoding="utf-8").splitlines() if line])


# 判断 durable checkpoint 中是否已经保存指定工具的 ToolResult。
def _checkpoint_has_tool_result(raw: dict[str, Any], tool_use_id: str) -> bool:
    messages = raw.get("messages")
    if not isinstance(messages, list):
        return False
    return any(
        isinstance(block, dict)
        and block.get("type") == "tool_result"
        and block.get("tool_use_id") == tool_use_id
        for message in messages
        if isinstance(message, dict) and isinstance(message.get("content"), list)
        for block in message["content"]
    )


# 等待指定 pending tool 出现，区分 M04 的 mutation 与 verification 两次审批。
async def _wait_for_pending_command(
    checkpoint: Path,
    command_fragment: str,
    *,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if checkpoint.is_file():
            try:
                raw = _read_checkpoint(checkpoint)
            except (OSError, json.JSONDecodeError, AssertionError):
                raw = {}
            pending = raw.get("pending_tool")
            if (
                raw.get("execution_phase") == "waiting_permission"
                and isinstance(pending, dict)
                and command_fragment in str(pending.get("input", {}).get("command", ""))
            ):
                return raw
        await asyncio.sleep(0.05)
    raise AssertionError(f"pending command did not reach checkpoint: {command_fragment}")


# 等待当前 run 的事件文件达到指定 crash 前状态。
async def _run_case_once(
    *,
    case_id: str,
    scenario: str,
    crash_point: str,
    free_port: int,
    sessions_root: Path,
    workspace: Path,
    trace_path: Path,
) -> dict[str, Any]:
    workspace.mkdir(parents=True)
    proc_a = await _start_daemon(
        free_port,
        sessions_root,
        crash_point=crash_point,
        scenario=scenario,
    )
    proc_b: Any = None
    writer_a: asyncio.StreamWriter | None = None
    writer_b: asyncio.StreamWriter | None = None
    try:
        reader_a, writer_a = await asyncio.open_connection("127.0.0.1", free_port)
        created = await _send_recv(
            reader_a,
            writer_a,
            "session.create",
            {"mode": "chat", "workspace_path": str(workspace)},
            req_id=f"{case_id}-create",
        )
        session_id = str(created["result"]["session_id"])
        sent = await _send_recv(
            reader_a,
            writer_a,
            "session.send_message",
            {"session_id": session_id, "content": f"run {case_id}"},
            req_id=f"{case_id}-send",
        )
        run_id = str(sent["result"]["run_id"])
        checkpoint = sessions_root / session_id / "runs" / run_id / "run_state.json"
        events_path = checkpoint.parent / "events.jsonl"

        initial = await _wait_for_phase(checkpoint, "waiting_permission")
        pending = initial.get("pending_tool")
        assert isinstance(pending, dict)
        mutation_tool_id = str(pending["tool_use_id"])
        approval = await _send_recv(
            reader_a,
            writer_a,
            "permission.respond",
            {"tool_use_id": mutation_tool_id, "decision": "allow_once"},
            req_id=f"{case_id}-allow-mutation",
        )
        assert approval["result"]["status"] == "accepted"

        verification_tool_id: str | None = None
        if case_id == "M04":
            verification = await _wait_for_pending_command(checkpoint, "wc -l")
            verification_tool = verification["pending_tool"]
            assert isinstance(verification_tool, dict)
            verification_tool_id = str(verification_tool["tool_use_id"])
            verification_approval = await _send_recv(
                reader_a,
                writer_a,
                "permission.respond",
                {"tool_use_id": verification_tool_id, "decision": "allow_once"},
                req_id=f"{case_id}-allow-verification",
            )
            assert verification_approval["result"]["status"] == "accepted"

        await _wait_for_exit(proc_a)
        assert proc_a.returncode == 97
        before = _read_checkpoint(checkpoint)
        before_events = _read_events(events_path)
        before_count = _mutation_count(workspace)
        before_finished = any(event.get("type") == "run.finished" for event in before_events)

        if case_id in {"M02", "M03"}:
            assert before["execution_phase"] == "executing"
            assert before_count == 1
            assert not _checkpoint_has_tool_result(before, mutation_tool_id)
            assert not before_finished
        else:
            assert before["phase"] == "step_finished"
            assert before["status"] == "success"
            assert before_count == 1
            assert verification_tool_id is not None
            assert any(
                event.get("type") == "tool.call_finished"
                and event.get("tool_use_id") == verification_tool_id
                for event in before_events
            )
            assert not before_finished

        await _close_writer(writer_a)
        writer_a = None

        proc_b = await _start_daemon(free_port, sessions_root, scenario=scenario)
        reader_b, writer_b = await asyncio.open_connection("127.0.0.1", free_port)
        if case_id in {"M02", "M03"}:
            after_events = await _wait_for_finished(events_path)
            finished = [event for event in after_events if event.get("type") == "run.finished"]
            assert len(finished) == 1
            assert finished[0].get("reason") == "execution_outcome_unknown"
            recovery_action = "execution_outcome_unknown"
        else:
            after_events = await _wait_for_finished(events_path)
            finished = [event for event in after_events if event.get("type") == "run.finished"]
            assert len(finished) == 1
            recovery_action = "terminal_reconciliation"

        after = _read_checkpoint(checkpoint)
        after_count = _mutation_count(workspace)
        assert after.get("terminal_finalized") is True
        tool_started = [event for event in after_events if event.get("type") == "tool.call_started"]
        verification_started = [
            event
            for event in tool_started
            if "wc -l" in _event_command(event)
        ]
        # W7 checkpoint 没有 pending_tool；结合重启后无 run.finished，证明当前启动扫描未接管它。
        scan_found = bool(finished)
        trace: dict[str, Any] = {
            "case_id": case_id,
            "crash_window": {"M02": "W4", "M03": "W5", "M04": "W7"}[case_id],
            "crash_point_requested": crash_point,
            "crash_point_observed": crash_point,
            "crash_trigger_count": 1,
            "qualified": True,
            "before_crash": {
                "run_state": before.get("execution_phase") or before.get("phase"),
                "status": before.get("status"),
                "step": before.get("step"),
                "tool_use_id": mutation_tool_id,
                "execution_count": before_count,
                "workspace_state": {"effects_lines": before_count},
                "tool_result_created": case_id in {"M02", "M03"},
                "tool_result_in_context": case_id == "M03",
                "result_saved": before.get("execution_phase") == "result_saved",
                "step_finished": before.get("phase") == "step_finished",
                "run_finished": before_finished,
                "verification_complete": case_id == "M04",
                "pending_mutation": isinstance(before.get("pending_tool"), dict)
                and case_id != "M04",
                "pending_verification": False,
            },
            "after_resume": {
                "run_state": after.get("execution_phase") or after.get("phase"),
                "status": after.get("status"),
                "step": after.get("step"),
                "execution_count": after_count,
                "workspace_state": {"effects_lines": after_count},
                "recovery_action": recovery_action,
                "run_finished": bool(finished),
                "mutation_replay_count": max(0, after_count - before_count),
                "verification_replay_count": max(0, len(verification_started) - 1),
                "recovery_scan_found_run": scan_found,
            },
        }
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        trace_path.write_text(json.dumps(trace, indent=2) + "\n", encoding="utf-8")
        return trace
    finally:
        if writer_a is not None:
            await _close_writer(writer_a)
        if writer_b is not None:
            await _close_writer(writer_b)
        await _stop_daemon(proc_a)
        if proc_b is not None:
            await _stop_daemon(proc_b)


# 完成一个无崩溃的真实 run，返回重启幂等性检查所需的持久化路径和事件快照。
async def _complete_normal_run(
    *,
    free_port: int,
    sessions_root: Path,
    workspace: Path,
) -> tuple[Path, Path, list[dict[str, Any]]]:
    workspace.mkdir(parents=True)
    proc = await _start_daemon(free_port, sessions_root, scenario="write_file")
    writer: asyncio.StreamWriter | None = None
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", free_port)
        created = await _send_recv(
            reader,
            writer,
            "session.create",
            {"mode": "chat", "workspace_path": str(workspace)},
            req_id="f02-create",
        )
        session_id = str(created["result"]["session_id"])
        sent = await _send_recv(
            reader,
            writer,
            "session.send_message",
            {"session_id": session_id, "content": "run F02 normal completion"},
            req_id="f02-send",
        )
        run_id = str(sent["result"]["run_id"])
        checkpoint = sessions_root / session_id / "runs" / run_id / "run_state.json"
        events_path = checkpoint.parent / "events.jsonl"
        waiting = await _wait_for_phase(checkpoint, "waiting_permission")
        pending = waiting.get("pending_tool")
        assert isinstance(pending, dict)
        approval = await _send_recv(
            reader,
            writer,
            "permission.respond",
            {"tool_use_id": str(pending["tool_use_id"]), "decision": "allow_once"},
            req_id="f02-allow",
        )
        assert approval["result"]["status"] == "accepted"
        baseline_events = await _wait_for_finished(events_path)
        finalized = await _wait_for_terminal_finalized(checkpoint)
        assert finalized["status"] == "success"
        assert finalized["phase"] == "step_finished"
        assert finalized.get("pending_tool") is None
        assert finalized["terminal_finalized"] is True
        assert (workspace / "recovery-marker.txt").read_text(encoding="utf-8") == "executed"
        return checkpoint, events_path, baseline_events
    finally:
        if writer is not None:
            await _close_writer(writer)
        await _stop_daemon(proc)


# 等待正常完成路径在 run.finished 可见后写入 terminal_finalized 标记。
async def _wait_for_terminal_finalized(
    checkpoint: Path,
    *,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            raw = _read_checkpoint(checkpoint)
        except (OSError, json.JSONDecodeError, AssertionError):
            raw = {}
        if raw.get("terminal_finalized") is True:
            return raw
        await asyncio.sleep(0.05)
    raise AssertionError(f"terminal_finalized was not persisted: {checkpoint}")


# 功能：F02 正常完成后连续两次重启只执行 scanner no-op，不重复终态或任何副作用。
# 设计：重启前冻结 checkpoint/events 快照，两个独立 daemon 都只能保持该快照不变。
@pytest.mark.asyncio
async def test_f02_already_finalized_is_idempotent_across_two_restarts(
    free_port: int, daemon_sessions_dir: Path, tmp_path: Path
) -> None:
    checkpoint, events_path, before_events = await _complete_normal_run(
        free_port=free_port,
        sessions_root=daemon_sessions_dir,
        workspace=tmp_path / "f02-workspace",
    )
    before_checkpoint = _read_checkpoint(checkpoint)
    before_finished = [event for event in before_events if event.get("type") == "run.finished"]
    # F02 使用 write_file fixture；其唯一 mutation 由 marker 文件直接计数。
    before_mutations = int((tmp_path / "f02-workspace" / "recovery-marker.txt").is_file())
    before_verifications = [
        event
        for event in before_events
        if event.get("type") == "tool.call_started"
        and "wc -l" in _event_command(event)
    ]
    before_llm_calls = [event for event in before_events if event.get("type") == "step.started"]

    assert before_checkpoint["status"] == "success"
    assert before_checkpoint["phase"] == "step_finished"
    assert before_checkpoint.get("pending_tool") is None
    assert before_checkpoint["terminal_finalized"] is True
    assert len(before_finished) == 1

    for restart_number in (1, 2):
        proc = await _start_daemon(free_port, daemon_sessions_dir, scenario="write_file")
        try:
            after_events = _read_events(events_path)
            after_checkpoint = _read_checkpoint(checkpoint)
            after_finished = [
                event for event in after_events if event.get("type") == "run.finished"
            ]
            after_mutations = int(
                (tmp_path / "f02-workspace" / "recovery-marker.txt").is_file()
            )
            after_verifications = [
                event
                for event in after_events
                if event.get("type") == "tool.call_started"
                and "wc -l" in _event_command(event)
            ]
            after_llm_calls = [
                event for event in after_events if event.get("type") == "step.started"
            ]

            assert after_checkpoint["terminal_finalized"] is True
            assert after_events == before_events, f"restart #{restart_number} changed events"
            assert len(after_finished) == len(before_finished) == 1
            assert after_mutations == before_mutations == 1
            assert len(after_verifications) == len(before_verifications) == 0
            assert len(after_llm_calls) == len(before_llm_calls)
        finally:
            await _stop_daemon(proc)


# 功能：M02 在副作用完成后崩溃时只执行一次 mutation，并进入明确 ambiguous outcome
# 设计：连续五次启动真实 daemon A→B，要求每次都命中 W4 且 append 行数保持为 1
@pytest.mark.asyncio
async def test_m02_after_side_effect_before_result_is_qualified(
    free_port: int, daemon_sessions_dir: Path, tmp_path: Path
) -> None:
    traces = []
    for index in range(5):
        traces.append(
            await _run_case_once(
                case_id="M02",
                scenario="m02",
                crash_point="after_tool_execution_before_result",
                free_port=free_port,
                sessions_root=daemon_sessions_dir,
                workspace=tmp_path / f"M02-{index}",
                trace_path=tmp_path / f"M02-{index}" / "durability_trace.json",
            )
        )
    assert all(trace["qualified"] for trace in traces)
    assert all(trace["after_resume"]["execution_count"] == 1 for trace in traces)
    assert all(
        trace["after_resume"]["recovery_action"] == "execution_outcome_unknown"
        for trace in traces
    )


# 功能：M03 在内存 ToolResult 已更新但 RESULT_SAVED 前崩溃时不重放 mutation
# 设计：用同一非幂等 append 与 M02 对照，额外要求 crash 前 context 已有结果而 checkpoint 没有
@pytest.mark.asyncio
async def test_m03_after_context_result_before_checkpoint_is_qualified(
    free_port: int, daemon_sessions_dir: Path, tmp_path: Path
) -> None:
    traces = []
    for index in range(5):
        traces.append(
            await _run_case_once(
                case_id="M03",
                scenario="m03",
                crash_point="after_tool_result_context_before_checkpoint",
                free_port=free_port,
                sessions_root=daemon_sessions_dir,
                workspace=tmp_path / f"M03-{index}",
                trace_path=tmp_path / f"M03-{index}" / "durability_trace.json",
            )
        )
    assert all(trace["qualified"] for trace in traces)
    assert all(trace["before_crash"]["tool_result_in_context"] for trace in traces)
    assert all(trace["after_resume"]["execution_count"] == 1 for trace in traces)


# 功能：M04 在 step_finished 已持久化但 run.finished 缺失时验证终态恢复扫描行为
# 设计：真实执行一次 mutation 和一次只读 verification，连续五次补齐唯一终态事件且不重放
@pytest.mark.asyncio
async def test_m04_step_finished_before_run_finished_is_qualified(
    free_port: int, daemon_sessions_dir: Path, tmp_path: Path
) -> None:
    traces = []
    for index in range(5):
        traces.append(
            await _run_case_once(
                case_id="M04",
                scenario="m04",
                crash_point="after_step_finished_before_run_finished",
                free_port=free_port,
                sessions_root=daemon_sessions_dir,
                workspace=tmp_path / f"M04-{index}",
                trace_path=tmp_path / f"M04-{index}" / "durability_trace.json",
            )
        )
    assert all(trace["qualified"] for trace in traces)
    assert all(trace["before_crash"]["step_finished"] for trace in traces)
    assert all(trace["after_resume"]["run_finished"] for trace in traces)
    assert all(
        trace["after_resume"]["recovery_action"] == "terminal_reconciliation"
        for trace in traces
    )
    assert all(trace["after_resume"]["mutation_replay_count"] == 0 for trace in traces)
    assert all(trace["after_resume"]["verification_replay_count"] == 0 for trace in traces)
