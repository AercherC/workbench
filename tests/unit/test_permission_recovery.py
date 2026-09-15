"""审批等待、终态区分、持久交接与 workspace 边界回归测试。"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import BaseModel

from kama_claude.core.config import KamaConfig
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import AgentLoop
from kama_claude.core.permissions.manager import PendingPermission, PermissionManager
from kama_claude.core.permissions.policy import (
    PermissionDecision,
    ToolPolicy,
    matches_outside_cwd,
)
from kama_claude.core.run_state import (
    ExecutionPhase,
    read_execution_phase,
    write_run_checkpoint,
)
from kama_claude.core.runner import AgentRunner
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore
from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.registry import ToolRegistry


class _Provider:
    """记录模型调用次数并按序返回固定响应。"""

    def __init__(self, responses: list[LlmResponse]) -> None:
        self.responses = iter(responses)
        self.calls = 0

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
        self.calls += 1
        return next(self.responses)


class _Probe(BaseTool):
    """记录工具实际执行次数，证明审批前没有副作用。"""

    name = "guarded_cmd"
    description = "test tool"
    input_schema: dict[str, object] = {"type": "object"}

    def __init__(self) -> None:
        self.calls = 0

    async def invoke(self, params: dict[str, object]) -> ToolResult:
        self.calls += 1
        return ToolResult("executed")


class _BlockingProbe(_Probe):
    """在工具真正开始后暂停，供测试读取 EXECUTING 检查点。"""

    def __init__(self) -> None:
        super().__init__()
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    # 记录工具已进入副作用边界并等待测试放行
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        self.calls += 1
        self.entered.set()
        await self.release.wait()
        return ToolResult("executed")


# 构造带 assistant tool_use 的 run_state，供不同执行阶段恢复测试复用
def _make_phase_checkpoint(
    tmp_path: Path,
    call: ToolCallBlock,
    phase: ExecutionPhase,
    *,
    with_result: bool = False,
) -> tuple[SessionStore, Session, Path]:
    store = SessionStore(tmp_path / "sessions")
    session = Session(
        id="sess-phase",
        mode="one_shot",
        status="active",
        title="phase recovery",
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
        run_ids=["run-phase"],
    )
    store.write_meta(session)
    store.append_message(session.id, "user", "run goal")
    context = ExecutionContext(
        run_id="run-phase",
        goal="run goal",
        max_steps=4,
        prefill_messages=[{"role": "user", "content": "run goal"}],
    )
    context.add_assistant_message([
        {"type": "tool_use", "id": call.id, "name": call.name, "input": call.input}
    ])
    result = None
    if with_result:
        context.add_tool_result(call.id, "already saved")
        result = {"content": "already saved", "is_error": False, "error_type": None}
    checkpoint_path = store.runs_dir(session.id) / "run-phase" / "run_state.json"
    write_run_checkpoint(
        checkpoint_path,
        context,
        [call],
        phase="tool_calls",
        execution_phase=phase,
        execution_result=result,
    )
    return store, session, checkpoint_path


# 构造恢复回调请求，保持 request 与 run_state 的稳定 ID 一致
def _phase_request(session: Session, call: ToolCallBlock, checkpoint_path: Path) -> dict[str, object]:
    return {
        "tool_use_id": call.id,
        "run_id": session.run_ids[0],
        "session_id": session.id,
        "checkpoint_path": str(checkpoint_path),
    }


# 功能：用户超过旧 60 秒等待窗口仍未回复时，审批请求保持唯一且模型不前进
# 设计：使用 timeout_s=0 的真实 PermissionManager 与 AgentLoop，短暂让出事件循环后检查 provider/step/event，
#       再批准同一 id，证明原 tool_use 继续而不是重新生成一轮模型响应
async def test_pending_waits_once_without_model_progress() -> None:
    bus = EventBus()
    events: list[BaseModel] = []

    async def collect(event: BaseModel) -> None:
        events.append(event)

    bus.subscribe(collect)
    manager = PermissionManager(
        policies={"guarded_cmd": ToolPolicy(default=PermissionDecision.ASK)},
        timeout_s=0,
    )
    provider = _Provider([
        LlmResponse(
            stop_reason="tool_use",
            tool_calls=[ToolCallBlock(id="approval-1", name="guarded_cmd", input={})],
        ),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    probe = _Probe()
    registry = ToolRegistry()
    registry.register(probe)
    loop = AgentLoop(provider, registry, bus, permission_manager=manager, session_id="s1")
    context = ExecutionContext(run_id="run-1", goal="g", max_steps=4)
    task = asyncio.create_task(loop.run(context))

    await asyncio.sleep(0.15)
    assert not task.done()
    assert provider.calls == 1
    assert context.step == 1
    assert probe.calls == 0
    assert len(manager.pending_requests("s1")) == 1
    assert [event.type for event in events].count("permission.requested") == 1
    assert not [event for event in events if event.type == "tool.call_failed"]

    ack = manager.respond("approval-1", "allow_once")
    assert ack.ok is True and ack.status == "accepted"
    await asyncio.wait_for(task, timeout=2)

    assert provider.calls == 2
    assert probe.calls == 1
    assert context.status == "success"
    assert [event.type for event in events].count("permission.requested") == 1


# 功能：明确拒绝、超时和取消分别返回不同的原因，迟到回复不会重新执行
# 设计：三个独立 manager 走真实等待/终止路径，断言协议层 decision 与持久状态均不混成 user deny
async def test_permission_terminal_reasons_are_distinct() -> None:
    async def emit(_event: dict[str, object]) -> None:
        return None

    explicit = PermissionManager(timeout_s=0)
    explicit_task = asyncio.create_task(
        explicit.check_and_wait("deny-1", "guarded_cmd", {}, "s1", emit)
    )
    await asyncio.sleep(0)
    explicit.respond("deny-1", "deny_once")
    assert await explicit_task == (False, "deny_once")

    timeout = PermissionManager(timeout_s=0.01)
    assert await timeout.check_and_wait("timeout-1", "guarded_cmd", {}, "s1", emit) == (
        False,
        "timeout",
    )
    late = timeout.respond("timeout-1", "allow_once")
    assert late.status == "expired"

    cancelled = PermissionManager(timeout_s=0)
    cancelled_task = asyncio.create_task(
        cancelled.check_and_wait("cancel-1", "guarded_cmd", {}, "s1", emit)
    )
    await asyncio.sleep(0)
    cancelled.cancel_session("s1")
    assert await cancelled_task == (False, "cancelled")


# 功能：Core 重启模拟从 run_state 恢复同一等待请求，回复只接受一次并能明确报告重复
# 设计：只写唯一 run_state，再由新 PermissionManager 扫描重建内存 pending；恢复不发布新的 requested 事件
async def test_pending_state_roundtrip_and_duplicate_ack(tmp_path: Path) -> None:
    call = ToolCallBlock(id="persist-1", name="guarded_cmd", input={"command": "echo ok"})
    _store, session, _checkpoint = _make_phase_checkpoint(
        tmp_path, call, ExecutionPhase.WAITING_PERMISSION
    )
    manager = PermissionManager(timeout_s=0)
    assert manager.restore_run_states(tmp_path / "sessions") == 1
    restored = manager.pending_requests(session.id)
    assert len(restored) == 1
    assert restored[0]["tool_use_id"] == call.id
    accepted = manager.respond(call.id, "allow_once")
    duplicate = manager.respond(call.id, "allow_once")
    assert accepted.status == "accepted"
    assert duplicate.status == "duplicate"


# 功能：Core 重启后批准原 pending 请求时，Runner 直接执行 checkpoint 中的 tool_use
# 设计：首个 runner 在审批处取消，重载 PermissionManager 后通过恢复回调接管，断言只新增一次模型调用
async def test_runner_recovers_checkpoint_without_repeating_initial_model_call(
    tmp_path: Path,
) -> None:
    sessions = tmp_path / "sessions"
    store = SessionStore(sessions)
    session = Session(
        id="sess-recover",
        mode="one_shot",
        status="active",
        title="recovery",
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
        run_ids=["run-recover"],
    )
    store.write_meta(session)
    store.append_message(session.id, "user", "run goal")

    first_manager = PermissionManager(
        policies={"bash": ToolPolicy(default=PermissionDecision.ASK)},
        timeout_s=0,
    )
    first_provider = _Provider([
        LlmResponse(
            stop_reason="tool_use",
            tool_calls=[
                ToolCallBlock(id="recover-tool", name="bash", input={"command": "echo ok"})
            ],
        )
    ])
    first_runner = AgentRunner(
        KamaConfig(),
        bus=EventBus(),
        provider=first_provider,
        permission_manager=first_manager,
    )
    run_task = asyncio.create_task(
        first_runner.run_and_capture(
            "run goal", run_id="run-recover", session=session, store=store
        )
    )
    await asyncio.sleep(0.05)
    assert first_provider.calls == 1
    assert first_manager.pending_requests(session.id)
    first_manager.suspend_all()
    run_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run_task
    events_path = store.runs_dir(session.id) / "run-recover" / "events.jsonl"
    first_events = [
        json.loads(line)
        for line in events_path.read_text(encoding="utf-8").splitlines()
        if line
    ]
    assert [event for event in first_events if event["type"] == "run.finished"] == []
    assert store.read_messages(session.id) == [{"role": "user", "content": "run goal"}]

    second_manager = PermissionManager(
        policies={"bash": ToolPolicy(default=PermissionDecision.ASK)},
        timeout_s=0,
    )
    second_provider = _Provider([LlmResponse(stop_reason="end_turn", text="done")])
    second_runner = AgentRunner(
        KamaConfig(),
        bus=EventBus(),
        provider=second_provider,
        permission_manager=second_manager,
    )
    assert second_manager.restore_run_states(sessions) == 1
    recovered = asyncio.Event()

    async def resume(request: dict[str, object]) -> None:
        outcome = await second_runner.resume_pending_permission(
            request, session=session, store=store
        )
        assert outcome.status == "success"
        recovered.set()

    second_manager.set_resume_callback(resume)
    assert second_manager.respond("recover-tool", "allow_once").status == "accepted"
    await asyncio.wait_for(recovered.wait(), timeout=5)
    assert second_provider.calls == 1
    final_events = [
        json.loads(line)
        for line in events_path.read_text(encoding="utf-8").splitlines()
        if line
    ]
    finished = [event for event in final_events if event["type"] == "run.finished"]
    assert len(finished) == 1
    assert finished[0]["status"] == "success"


# 功能：workspace 内绝对路径和简单 cd 不触发越界审批，路径穿越与软链接外指向仍被拦截
# 设计：把同一策略分别喂入正常目录、父目录和 symlink 三类边界，证明放宽只基于最终真实路径
def test_workspace_heuristics_are_conservative(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "sub").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    link = workspace / "link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        link = None  # type: ignore[assignment]

    assert matches_outside_cwd(
        f"cat {workspace / 'sub' / 'file.txt'}", workspace=workspace, cwd=workspace
    ) is False
    assert matches_outside_cwd("cd sub && ls", workspace=workspace, cwd=workspace) is False
    assert matches_outside_cwd(
        f"cd sub && cat {outside / 'file.txt'}", workspace=workspace, cwd=workspace
    ) is True
    assert matches_outside_cwd("cd .. && ls", workspace=workspace / "sub", cwd=workspace / "sub") is True
    assert matches_outside_cwd(
        f"cat {outside / 'file.txt'}", workspace=workspace, cwd=workspace
    ) is True
    if link is not None:
        assert matches_outside_cwd(
            f"cat {link / 'file.txt'}", workspace=workspace, cwd=workspace
        ) is True


# 功能：Git Bash 的 /<盘符>/绝对路径在 Windows 上能识别为当前 workspace 内路径
# 设计：复现 agent_debug_challenge 的 cd /d/... 命令，并用另一盘符验证映射不会放宽外部路径
def test_git_bash_drive_path_is_normalized_only_inside_workspace(tmp_path: Path) -> None:
    if os.name != "nt":
        pytest.skip("Git Bash drive-path normalization is Windows-specific")
    workspace = (tmp_path / "agent_debug_challenge").resolve()
    workspace.mkdir()
    native = workspace.as_posix()
    assert len(native) >= 3 and native[1] == ":"
    git_bash_workspace = f"/{native[0].lower()}{native[2:]}"

    assert matches_outside_cwd(
        f"cd {git_bash_workspace} && python -m unittest discover -s tests -v",
        workspace=workspace,
        cwd=workspace,
    ) is False

    other_drive = "c" if native[0].lower() != "c" else "d"
    assert matches_outside_cwd(
        f"cd /{other_drive}/outside && python -m unittest discover -s tests -v",
        workspace=workspace,
        cwd=workspace,
    ) is True


# 功能：四个 ExecutionPhase 都能原子写入 run_state 并从中恢复
# 设计：逐态读取同一检查点，既验证枚举值序列化，也验证 pending_tool 携带稳定 tool_use_id
def test_execution_phase_roundtrip(tmp_path: Path) -> None:
    call = ToolCallBlock(id="phase-tool", name="guarded_cmd", input={})
    context = ExecutionContext(run_id="phase-run", goal="g", max_steps=2)
    checkpoint = tmp_path / "run_state.json"

    for phase in ExecutionPhase:
        write_run_checkpoint(
            checkpoint,
            context,
            [call],
            phase="tool_calls",
            execution_phase=phase,
        )
        raw = json.loads(checkpoint.read_text(encoding="utf-8"))
        assert read_execution_phase(raw) == phase
        assert raw["pending_tool"]["tool_use_id"] == call.id


# 功能：审批落盘为 APPROVED 后，恢复路径只执行原 tool_use 一次并继续原 run
# 设计：使用可控探针在工具入口暂停，分别观察 APPROVED/EXECUTING 两个持久阶段，再释放工具完成闭环
async def test_approved_phase_recovers_original_tool_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    call = ToolCallBlock(id="approved-tool", name="guarded_cmd", input={})
    store, session, checkpoint = _make_phase_checkpoint(
        tmp_path, call, ExecutionPhase.APPROVED
    )
    probe = _BlockingProbe()
    registry = ToolRegistry()
    registry.register(probe)
    manager = PermissionManager()
    manager._history[call.id] = PendingPermission(
        tool_use_id=call.id,
        run_id=session.run_ids[0],
        session_id=session.id,
        tool_name=call.name,
        params={},
        param_preview="",
        created_at=datetime.now(UTC).isoformat(),
        status="granted",
        decision="allow_once",
        reason="explicit",
        checkpoint_path=str(checkpoint),
    )
    provider = _Provider([LlmResponse(stop_reason="end_turn", text="done")])
    runner = AgentRunner(
        KamaConfig(), provider=provider, permission_manager=manager, bus=EventBus()
    )

    # 让恢复 runner 使用可计数的测试工具，避免把测试绑定到具体内置工具实现。
    def _registry(_self: AgentRunner, *_args: object, **_kwargs: object) -> ToolRegistry:
        return registry

    monkeypatch.setattr(AgentRunner, "_build_registry", _registry)
    outcome_task = asyncio.create_task(
        runner.resume_pending_permission(
            _phase_request(session, call, checkpoint), session=session, store=store
        )
    )
    await asyncio.wait_for(probe.entered.wait(), timeout=2)
    raw = json.loads(checkpoint.read_text(encoding="utf-8"))
    assert read_execution_phase(raw) == ExecutionPhase.EXECUTING
    probe.release.set()

    outcome = await asyncio.wait_for(outcome_task, timeout=5)
    assert outcome.status == "success"
    assert probe.calls == 1
    assert provider.calls == 1


# 功能：WAITING_PERMISSION、EXECUTING 和 RESULT_SAVED 恢复均不重复调用原工具
# 设计：同一可计数探针覆盖等待、未知副作用和已保存结果三种边界，区分失败原因与继续模型循环
@pytest.mark.parametrize(
    ("phase", "with_result", "expected_status", "expected_reason", "provider_calls"),
    [
        (ExecutionPhase.WAITING_PERMISSION, False, "failed", "runtime_error", 0),
        (ExecutionPhase.EXECUTING, False, "failed", "execution_outcome_unknown", 0),
        (ExecutionPhase.RESULT_SAVED, True, "success", None, 1),
    ],
)
async def test_recovery_phases_do_not_replay_tool(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    phase: ExecutionPhase,
    with_result: bool,
    expected_status: str,
    expected_reason: str | None,
    provider_calls: int,
) -> None:
    call = ToolCallBlock(id=f"{phase.value}-tool", name="guarded_cmd", input={})
    store, session, checkpoint = _make_phase_checkpoint(
        tmp_path, call, phase, with_result=with_result
    )
    probe = _Probe()
    registry = ToolRegistry()
    registry.register(probe)
    provider = _Provider([LlmResponse(stop_reason="end_turn", text="done")])
    runner = AgentRunner(KamaConfig(), provider=provider, bus=EventBus())

    # 把待恢复工具替换为可计数探针，确保断言覆盖真实 invoke 边界。
    def _registry(_self: AgentRunner, *_args: object, **_kwargs: object) -> ToolRegistry:
        return registry

    monkeypatch.setattr(AgentRunner, "_build_registry", _registry)
    outcome = await runner.resume_pending_permission(
        _phase_request(session, call, checkpoint), session=session, store=store
    )

    assert outcome.status == expected_status
    assert outcome.reason == expected_reason
    assert probe.calls == 0
    assert provider.calls == provider_calls


# 功能：损坏的恢复状态对客户端暴露唯一的 failed run.finished
# 设计：重复调用同一恢复入口，确认失败原因可见且终态事件不会因重试重复追加
async def test_corrupt_recovery_state_is_visible_and_idempotent(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "sessions")
    session = Session(
        id="sess-corrupt",
        mode="chat",
        status="active",
        title="corrupt recovery",
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-01T00:00:00+00:00",
        run_ids=["run-corrupt"],
    )
    store.write_meta(session)
    run_path = store.runs_dir(session.id) / "run-corrupt"
    run_path.mkdir(parents=True)
    checkpoint = run_path / "run_state.json"
    checkpoint.write_text("{not-json\n", encoding="utf-8")
    runner = AgentRunner(KamaConfig(), bus=EventBus())
    request = _phase_request(
        session,
        ToolCallBlock(id="corrupt-tool", name="guarded_cmd", input={}),
        checkpoint,
    )

    first = await runner.resume_pending_permission(request, session=session, store=store)
    second = await runner.resume_pending_permission(request, session=session, store=store)
    events = [
        json.loads(line)
        for line in (run_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    ]
    finished = [event for event in events if event.get("type") == "run.finished"]
    assert first.reason == second.reason == "recovery_state_corrupt"
    assert len(finished) == 1
    assert finished[0]["status"] == "failed"


# 功能：恢复时 workspace 消失会结束原 run 并保留可见失败原因
# 设计：checkpoint 本身有效但绑定目录不存在，确认不回退到 daemon cwd 继续执行工具
async def test_missing_recovery_workspace_is_visible(tmp_path: Path) -> None:
    call = ToolCallBlock(id="workspace-tool", name="guarded_cmd", input={})
    store, session, checkpoint = _make_phase_checkpoint(
        tmp_path, call, ExecutionPhase.APPROVED
    )
    session.workspace_path = str(tmp_path / "deleted-workspace")
    runner = AgentRunner(KamaConfig(), provider=_Provider([]), bus=EventBus())

    outcome = await runner.resume_pending_permission(
        _phase_request(session, call, checkpoint), session=session, store=store
    )
    raw = json.loads(checkpoint.read_text(encoding="utf-8"))
    events = [
        json.loads(line)
        for line in (checkpoint.parent / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    ]
    assert outcome.reason == "recovery_workspace_missing"
    assert raw["status"] == "failed"
    assert raw["reason"] == "recovery_workspace_missing"
    assert [event for event in events if event.get("type") == "run.finished"]


# 功能：恢复所需工具不存在时不执行未知工具并报告失败原因
# 设计：使用默认 registry 故意恢复不存在的工具，确保失败发生在 invoke_tool 之前
async def test_unavailable_recovery_tool_is_visible(tmp_path: Path) -> None:
    call = ToolCallBlock(id="missing-tool", name="guarded_cmd", input={})
    store, session, checkpoint = _make_phase_checkpoint(
        tmp_path, call, ExecutionPhase.APPROVED
    )
    runner = AgentRunner(KamaConfig(), provider=_Provider([]), bus=EventBus())

    outcome = await runner.resume_pending_permission(
        _phase_request(session, call, checkpoint), session=session, store=store
    )
    assert outcome.reason == "recovery_tool_unavailable"
    events = [
        json.loads(line)
        for line in (checkpoint.parent / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    ]
    assert [event for event in events if event.get("type") == "run.finished"]
