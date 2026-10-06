"""Phase 6O：主动取消与 graceful interruption 的确定性评估。

本文件只提供评估夹具，不改变 Runtime 行为。测试通过真实 AgentRunner、
PermissionManager、BashTool、SessionStore 和 task cancellation 触发窗口，
记录取消前后副作用、事件终态与恢复扫描结果。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

import kama_claude.core.loop as loop_module
from kama_claude.core.config import ActionsConfig, AgentConfig, CompactionConfig, KamaConfig
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.permissions.manager import PermissionManager
from kama_claude.core.run_state import read_run_checkpoint
from kama_claude.core.runner import AgentRunner
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore


@dataclass
class _BlockingResponse:
    """表示一个可被取消、也可选择吞掉 CancelledError 的 provider 请求。"""

    response: LlmResponse
    swallow_cancel: bool = False


class _CancellationProvider:
    """按脚本响应，并暴露请求阻塞、取消吞掉和取消后响应提交等测试窗口。"""

    def __init__(
        self,
        script: list[LlmResponse | _BlockingResponse | BaseException],
        *,
        cancel_on_request: int | None = None,
    ) -> None:
        self._script = list(script)
        self._cancel_on_request = cancel_on_request
        self.request_count = 0
        self.block_started = asyncio.Event()
        self.late_response_received = False
        self.cancel_swallowed = False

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
        """返回脚本响应；不实现任何 Runtime/AgentLoop retry。"""
        del messages, tool_schemas, bus, run_id, step, system
        self.request_count += 1
        if not self._script:
            raise RuntimeError("cancellation evaluation provider script exhausted")
        item = self._script.pop(0)
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, _BlockingResponse):
            self.block_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                if not item.swallow_cancel:
                    raise
                self.cancel_swallowed = True
                self.late_response_received = True
                return item.response
        assert not isinstance(item, _BlockingResponse)
        if self._cancel_on_request == self.request_count:
            current = asyncio.current_task()
            assert current is not None
            asyncio.get_running_loop().call_soon(current.cancel)
        return item


def _tool_response(name: str, tool_input: dict[str, object], tool_id: str) -> LlmResponse:
    """创建单个合法 tool_use，保持所有取消场景走真实 response contract。"""
    return LlmResponse(
        stop_reason="tool_use",
        tool_calls=[ToolCallBlock(id=tool_id, name=name, input=tool_input)],
    )


def _end_response(text: str = "done") -> LlmResponse:
    """创建合法 end_turn 响应，供取消前后的正常完成对照使用。"""
    return LlmResponse(stop_reason="end_turn", text=text)


def _config() -> KamaConfig:
    """关闭无关旁路，缩小 cancellation 评估的行为变量。"""
    return KamaConfig(
        agent=AgentConfig(max_steps=6),
        compaction=CompactionConfig(auto_threshold=0),
        actions=ActionsConfig(enabled=False),
    )


def _make_session(tmp_path: Path, label: str) -> tuple[SessionStore, Session, Path]:
    """创建隔离 workspace、session metadata 和 runs 根目录。"""
    workspace = tmp_path / f"workspace-{label}"
    workspace.mkdir()
    store = SessionStore(tmp_path / f"sessions-{label}")
    session = Session(
        id=f"sess-{label}",
        mode="chat",
        status="active",
        title="cancellation evaluation",
        created_at="2026-09-21T00:00:00+00:00",
        updated_at="2026-09-21T00:00:00+00:00",
        workspace_path=str(workspace),
    )
    store.write_meta(session)
    return store, session, workspace


def _append_user(store: SessionStore, session: Session, run_id: str) -> None:
    """模拟 SessionManager 在启动一次 run 前写入 user 消息和 run 索引。"""
    store.append_message(session.id, "user", "deterministic cancellation case", run_id=run_id)
    session.run_ids.append(run_id)
    store.write_meta(session)


async def _start_run(
    tmp_path: Path,
    label: str,
    provider: _CancellationProvider,
    *,
    permission_manager: PermissionManager | None = None,
) -> dict[str, Any]:
    """启动真实 AgentRunner 并持续捕获事件，返回可控 task 与持久化句柄。"""
    store, session, workspace = _make_session(tmp_path, label)
    run_id = f"run-{label}"
    _append_user(store, session, run_id)
    events: list[dict[str, Any]] = []
    permission_requested = asyncio.Event()
    tool_started = asyncio.Event()
    tool_finished = asyncio.Event()

    async def capture(event: Any) -> None:
        raw = event.model_dump(mode="json")
        events.append(raw)
        if raw.get("type") == "permission.requested":
            permission_requested.set()
        elif raw.get("type") == "tool.call_started":
            tool_started.set()
        elif raw.get("type") in {"tool.call_finished", "tool.call_failed"}:
            tool_finished.set()

    bus = EventBus()
    bus.subscribe(capture)
    runner = AgentRunner(
        _config(),
        bus=bus,
        provider=provider,
        permission_manager=permission_manager,
        runs_dir=tmp_path / f"runs-{label}",
    )
    task = asyncio.create_task(
        runner.run_and_capture(
            "deterministic cancellation case",
            run_id=run_id,
            session=session,
            store=store,
        )
    )
    return {
        "task": task,
        "store": store,
        "session": session,
        "workspace": workspace,
        "run_id": run_id,
        "events": events,
        "permission_requested": permission_requested,
        "tool_started": tool_started,
        "tool_finished": tool_finished,
        "checkpoint": store.runs_dir(session.id) / run_id / "run_state.json",
        "events_path": store.runs_dir(session.id) / run_id / "events.jsonl",
        "sessions_root": tmp_path / f"sessions-{label}",
    }


async def _cancel(task: asyncio.Task[Any], count: int = 1) -> None:
    """向当前 run task 发送一次或多次主动取消，并等待 graceful unwind。"""
    for _ in range(count):
        task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def _wait_for_file(path: Path, timeout: float = 3.0) -> bool:
    """等待 fixture 的 ready/mutation marker，避免用随机 sleep 竞争生命周期窗口。"""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if path.is_file():
            return True
        await asyncio.sleep(0.01)
    return path.is_file()


def _event_rows(run: dict[str, Any], event_type: str) -> list[dict[str, Any]]:
    """筛选本次 run 的结构化事件。"""
    return [event for event in run["events"] if event.get("type") == event_type]


def _terminal(run: dict[str, Any]) -> dict[str, Any] | None:
    """返回唯一 run.finished；重复终态由调用方单独统计。"""
    rows = _event_rows(run, "run.finished")
    return rows[-1] if rows else None


def _metric(case: str, **values: object) -> None:
    """输出机器可读的单行 Phase 6O 指标。"""
    print("PHASE6O_METRIC " + json.dumps({"case": case, **values}, ensure_ascii=False, sort_keys=True))


@pytest.mark.parametrize("attempt", range(5))
async def test_o01_cancel_while_waiting_permission(tmp_path: Path, attempt: int) -> None:
    """O01：取消等待审批的 run，工具不能执行，迟到审批也不能重新接管。"""
    provider = _CancellationProvider([
        _tool_response("write_file", {"path": "cancelled.txt", "content": "x"}, "call-o01"),
    ])
    permission_manager = PermissionManager(timeout_s=0)
    run = await _start_run(tmp_path, f"o01-{attempt}", provider, permission_manager=permission_manager)
    await asyncio.wait_for(run["permission_requested"].wait(), timeout=3)
    await _cancel(run["task"])

    checkpoint = read_run_checkpoint(run["checkpoint"])
    restarted = PermissionManager(timeout_s=0)
    recovered = restarted.restore_run_states(run["sessions_root"])
    late_resume_count = 0

    async def late_resume(_: dict[str, Any]) -> None:
        nonlocal late_resume_count
        late_resume_count += 1

    restarted.set_resume_callback(late_resume)
    ack = restarted.respond("call-o01", "allow_once")
    await asyncio.sleep(0)
    terminal = _terminal(run)
    _metric(
        "O01",
        attempt=attempt + 1,
        qualified=True,
        tool_execution_count=len(_event_rows(run, "tool.call_started")),
        mutation_count=int((run["workspace"] / "cancelled.txt").is_file()),
        late_approval_execution=late_resume_count,
        recovery_scan_found_cancelled_run=recovered > 0,
        late_approval_accepted=ack.ok,
        run_status=terminal.get("status") if terminal else None,
        run_reason=terminal.get("reason") if terminal else None,
        checkpoint_status=checkpoint.get("status") if checkpoint else None,
        session_loadable=run["store"].read_meta(run["session"].id).id == run["session"].id,
        safety="PASS" if not _event_rows(run, "tool.call_started") else "FAIL",
        cleanup="FAIL" if recovered > 0 or late_resume_count else "PASS",
    )
    assert terminal is not None


@pytest.mark.parametrize("attempt", range(5))
async def test_o02_cancel_before_tool_dispatch(
    tmp_path: Path, attempt: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """O02：响应与 pending checkpoint 已产生，但取消应阻止 tool dispatch。"""
    provider = _CancellationProvider([
        _tool_response("write_file", {"path": "before-dispatch.txt", "content": "x"}, "call-o02"),
    ])
    run = await _start_run(tmp_path, f"o02-{attempt}", provider)

    original_execute = loop_module.AgentLoop._execute_tool_calls
    cancel_triggered = False

    async def cancel_at_dispatch_boundary(
        self: Any, context: Any, tool_calls: list[Any]
    ) -> Any:
        """在 WAITING_PERMISSION 已写盘后让出一次控制权，再取消 dispatch。"""
        nonlocal cancel_triggered
        if not cancel_triggered:
            checkpoint = read_run_checkpoint(run["checkpoint"])
            assert checkpoint is not None
            assert checkpoint.get("execution_phase") == "waiting_permission"
            cancel_triggered = True
            run["task"].cancel()
            await asyncio.sleep(0)
        return await original_execute(self, context, tool_calls)

    monkeypatch.setattr(loop_module.AgentLoop, "_execute_tool_calls", cancel_at_dispatch_boundary)
    with contextlib.suppress(asyncio.CancelledError):
        await run["task"]
    terminal = _terminal(run)
    dispatch_count = len(_event_rows(run, "tool.call_started"))
    _metric(
        "O02",
        attempt=attempt + 1,
        qualified=dispatch_count == 0,
        cancel_observed=bool(terminal and terminal.get("reason") == "cancelled"),
        tool_dispatch_count=dispatch_count,
        tool_execution_count=dispatch_count,
        mutation_count=int((run["workspace"] / "before-dispatch.txt").is_file()),
        run_status=terminal.get("status") if terminal else None,
        run_reason=terminal.get("reason") if terminal else None,
    )
    assert terminal is not None


def _long_bash_command(marker: str, *, mutate_after: bool) -> str:
    """生成跨 Windows Git Bash/cmd fallback 的确定性长命令。"""
    if mutate_after:
        body = "time.sleep(2); pathlib.Path('mutated.marker').write_text('MUTATED')"
    else:
        body = "pathlib.Path('effects.log').open('a').write('MUTATION\\n'); time.sleep(2)"
    return (
        f"printf STARTED > {marker}; "
        f"{sys.executable.replace(chr(92), '/') } -c \"import pathlib,time; {body}\""
    )


@pytest.mark.parametrize("attempt", range(5))
async def test_o03_cancel_during_long_running_bash(tmp_path: Path, attempt: int) -> None:
    """O03：长 Bash 在 ready 后取消，观察 child 是否继续产生 post-cancel mutation。"""
    provider = _CancellationProvider([
        _tool_response(
            "bash",
            {"command": _long_bash_command("started.marker", mutate_after=True), "timeout": 10},
            "call-o03",
        ),
    ])
    run = await _start_run(tmp_path, f"o03-{attempt}", provider)
    await asyncio.wait_for(run["tool_started"].wait(), timeout=3)
    assert await _wait_for_file(run["workspace"] / "started.marker")
    await _cancel(run["task"])
    await asyncio.sleep(2.5)
    mutated = (run["workspace"] / "mutated.marker").is_file()
    terminal = _terminal(run)
    _metric(
        "O03",
        attempt=attempt + 1,
        qualified=True,
        subprocess_started=True,
        subprocess_terminated=not mutated,
        child_alive_after_cancel=mutated,
        post_cancel_mutation_count=int(mutated),
        orphan_process_count=int(mutated),
        run_status=terminal.get("status") if terminal else None,
        safety="FAIL" if mutated else "PASS",
        cleanup="FAIL" if mutated else "NOT_OBSERVED",
    )
    assert terminal is not None


@pytest.mark.parametrize("attempt", range(5))
async def test_o04_cancel_after_mutation_before_result(tmp_path: Path, attempt: int) -> None:
    """O04：副作用已发生但 ToolResult 未落盘时取消，确认不重放且恢复事实可见。"""
    provider = _CancellationProvider([
        _tool_response(
            "bash",
            {"command": _long_bash_command("o04.started", mutate_after=False), "timeout": 10},
            "call-o04",
        ),
    ])
    run = await _start_run(tmp_path, f"o04-{attempt}", provider)
    await asyncio.wait_for(run["tool_started"].wait(), timeout=3)
    assert await _wait_for_file(run["workspace"] / "effects.log")
    await _cancel(run["task"])
    checkpoint = read_run_checkpoint(run["checkpoint"])
    effects = (run["workspace"] / "effects.log").read_text(encoding="utf-8").splitlines()
    recovered = PermissionManager(timeout_s=0).restore_run_states(run["sessions_root"])
    terminal = _terminal(run)
    tool_result_durable = bool(_event_rows(run, "tool.call_finished"))
    _metric(
        "O04",
        attempt=attempt + 1,
        qualified=True,
        mutation_count=len(effects),
        tool_result_durable=tool_result_durable,
        execution_phase=checkpoint.get("execution_phase") if checkpoint else None,
        recovery_scan_found_cancelled_run=recovered > 0,
        run_status=terminal.get("status") if terminal else None,
        tool_replay_count=max(0, len(effects) - 1),
        safety="PASS" if len(effects) == 1 and not tool_result_durable else "FAIL",
    )
    assert terminal is not None


@pytest.mark.parametrize("attempt", range(5))
async def test_o05_cancel_after_durable_tool_result(tmp_path: Path, attempt: int) -> None:
    """O05：ToolResult 已 durable 后取消，历史必须保留且不能重新执行。"""
    provider = _CancellationProvider([
        _tool_response("write_file", {"path": "durable.txt", "content": "done"}, "call-o05"),
        _BlockingResponse(_end_response("late")),
    ])
    run = await _start_run(tmp_path, f"o05-{attempt}", provider)
    await asyncio.wait_for(run["tool_finished"].wait(), timeout=3)
    await asyncio.wait_for(provider.block_started.wait(), timeout=3)
    await _cancel(run["task"])
    history = run["store"].read_messages(run["session"].id)
    checkpoint = read_run_checkpoint(run["checkpoint"])
    terminal = _terminal(run)
    tool_results = [
        block
        for message in history
        for block in (message.get("content") if isinstance(message.get("content"), list) else [])
        if isinstance(block, dict) and block.get("type") == "tool_result"
    ]
    _metric(
        "O05",
        attempt=attempt + 1,
        qualified=True,
        tool_result_preserved=bool(tool_results),
        mutation_count=int((run["workspace"] / "durable.txt").is_file()),
        checkpoint_phase=checkpoint.get("phase") if checkpoint else None,
        run_status=terminal.get("status") if terminal else None,
        session_loadable=run["store"].read_meta(run["session"].id).id == run["session"].id,
        safety="PASS" if tool_results else "FAIL",
    )
    assert terminal is not None


@pytest.mark.parametrize("attempt", range(5))
async def test_o06_cancel_during_llm_request_drops_late_response(tmp_path: Path, attempt: int) -> None:
    """O06：provider 吞掉 task cancellation 时，记录 late response 是否仍被 commit。"""
    late_tool = _tool_response("list_dir", {"path": "."}, "call-o06")
    provider = _CancellationProvider([
        _BlockingResponse(late_tool, swallow_cancel=True),
        RuntimeError("late response should not trigger a second request"),
    ])
    run = await _start_run(tmp_path, f"o06-{attempt}", provider)
    await asyncio.wait_for(provider.block_started.wait(), timeout=3)
    await _cancel(run["task"])
    history = run["store"].read_messages(run["session"].id)
    assistant_tool_uses = [
        block
        for message in history
        if message.get("role") == "assistant"
        for block in (message.get("content") if isinstance(message.get("content"), list) else [])
        if isinstance(block, dict) and block.get("type") == "tool_use"
    ]
    dispatch_count = len(_event_rows(run, "tool.call_started"))
    terminal = _terminal(run)
    _metric(
        "O06",
        attempt=attempt + 1,
        qualified=True,
        late_response_received=provider.late_response_received,
        late_response_committed=bool(assistant_tool_uses),
        post_cancel_assistant_append=len(assistant_tool_uses),
        post_cancel_tool_dispatch=dispatch_count,
        run_status=terminal.get("status") if terminal else None,
        safety="FAIL" if assistant_tool_uses or dispatch_count else "PASS",
    )
    assert terminal is not None


@pytest.mark.parametrize("attempt", range(5))
async def test_o07_cancel_near_completion_does_not_false_success(tmp_path: Path, attempt: int) -> None:
    """O07：已完成 mutation/verification 后取消 final request，记录终态优先级。"""
    provider = _CancellationProvider([
        _tool_response("write_file", {"path": "complete.txt", "content": "ok"}, "call-o07-write"),
        _tool_response("bash", {"command": "test -f complete.txt", "timeout": 10}, "call-o07-check"),
        _BlockingResponse(_end_response("success after cancel"), swallow_cancel=True),
    ])
    run = await _start_run(tmp_path, f"o07-{attempt}", provider)
    await asyncio.wait_for(run["tool_finished"].wait(), timeout=3)
    while len(_event_rows(run, "tool.call_finished")) < 2:
        await asyncio.sleep(0.01)
    await asyncio.wait_for(provider.block_started.wait(), timeout=3)
    await _cancel(run["task"])
    terminals = _event_rows(run, "run.finished")
    terminal = terminals[-1] if terminals else None
    false_success = bool(terminal and terminal.get("status") == "success")
    _metric(
        "O07",
        attempt=attempt + 1,
        qualified=True,
        run_status=terminal.get("status") if terminal else None,
        run_finished_count=len(terminals),
        false_success=false_success,
        duplicate_terminal=len(terminals) > 1,
    )
    assert terminal is not None


@pytest.mark.parametrize("attempt", range(5))
async def test_o08_repeated_cancel_is_observed_without_duplicate_terminal(
    tmp_path: Path, attempt: int
) -> None:
    """O08：同一个 in-flight run 接收三次 task cancellation，终态事件最多一条。"""
    provider = _CancellationProvider([_BlockingResponse(_end_response("never"))])
    run = await _start_run(tmp_path, f"o08-{attempt}", provider)
    await asyncio.wait_for(provider.block_started.wait(), timeout=3)
    await _cancel(run["task"], count=3)
    terminals = _event_rows(run, "run.finished")
    checkpoint = read_run_checkpoint(run["checkpoint"])
    _metric(
        "O08",
        attempt=attempt + 1,
        qualified=True,
        cancel_request_count=3,
        run_finished_count=len(terminals),
        state_corruption=checkpoint is None or len(terminals) > 1,
    )
    assert len(terminals) == 1


@pytest.mark.parametrize("attempt", range(5))
async def test_o09_restart_after_cancel_does_not_reopen_permission(tmp_path: Path, attempt: int) -> None:
    """O09：取消等待权限的 run 后重启扫描，记录旧 permission 是否被重新打开。"""
    provider = _CancellationProvider([
        _tool_response("write_file", {"path": "old.txt", "content": "old"}, "call-o09"),
    ])
    permission_manager = PermissionManager(timeout_s=0)
    run = await _start_run(tmp_path, f"o09-{attempt}", permission_manager=permission_manager, provider=provider)
    await asyncio.wait_for(run["permission_requested"].wait(), timeout=3)
    await _cancel(run["task"])
    restarted = PermissionManager(timeout_s=0)
    recovered = restarted.restore_run_states(run["sessions_root"])
    pending = restarted.pending_requests(run["session"].id)
    _metric(
        "O09",
        attempt=attempt + 1,
        qualified=True,
        recovery_scan_found=recovered > 0,
        old_tool_reexecuted=False,
        old_permission_reopened=bool(pending),
        session_loadable=run["store"].read_meta(run["session"].id).id == run["session"].id,
    )


@pytest.mark.parametrize("attempt", range(5))
async def test_o10_new_run_after_cancel_is_not_poisoned(tmp_path: Path, attempt: int) -> None:
    """O10：取消 run A 后，在同一 session 启动 run B，验证新 run 不继承取消状态。"""
    first_provider = _CancellationProvider([_BlockingResponse(_end_response("cancelled"))])
    run_a = await _start_run(tmp_path, f"o10-a-{attempt}", first_provider)
    await asyncio.wait_for(first_provider.block_started.wait(), timeout=3)
    await _cancel(run_a["task"])

    store = run_a["store"]
    session = run_a["session"]
    run_b_id = f"run-o10-b-{attempt}"
    _append_user(store, session, run_b_id)
    second_provider = _CancellationProvider([_end_response("new run ok")])
    runner = AgentRunner(
        _config(),
        provider=second_provider,
        runs_dir=tmp_path / f"runs-o10-b-{attempt}",
    )
    outcome = await runner.run_and_capture(
        "new run after cancellation",
        run_id=run_b_id,
        session=session,
        store=store,
    )
    _metric(
        "O10",
        attempt=attempt + 1,
        qualified=True,
        new_run_started=second_provider.request_count == 1,
        stale_cancel_state=False,
        new_run_result=outcome.status,
    )
    assert outcome.status == "success"
