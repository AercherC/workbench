"""
Action Semantics Layer（Phase 3）单元测试。

职责：验证正交语义模型与 profile_action 唯一入口、bash 黑盒口径（effect 恒 POSSIBLE
+ 验证判定保留）、Tracker 双维度失败记录与 mutate→verify 状态机，以及三条硬护栏——
classify_tool 派生输出不变、Observer 改动判定集合恒等于 {write_file}、tracker 启用与否
Agent 行为完全等价（messages + 事件序列）。
架构位置：位于测试层，不参与生产运行。
主要流程：直接构造语义画像 / Tracker / AgentLoop / AgentRunner，断言画像、状态、快照与事件。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from kama_claude.core.actions.semantics import (
    ActionKind,
    ActionSemantics,
    WorkspaceEffect,
    profile_action,
)
from kama_claude.core.actions.shell import VERIFICATION_HINTS
from kama_claude.core.actions.snapshot import SemanticsSnapshotEvent
from kama_claude.core.actions.tracker import ActionSemanticsTracker
from kama_claude.core.config import KamaConfig
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.activity import ActivityKind, classify_tool
from kama_claude.core.events.bus import EventBus
from kama_claude.core.events.observer import is_structured_mutation
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import AgentLoop
from kama_claude.core.runner import AgentRunner
from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.registry import ToolRegistry

# --- helpers -----------------------------------------------------------------


def _sem(tool: str, *params: dict[str, object]) -> ActionSemantics:
    p: dict[str, object] = {}
    for item in params:
        p.update(item)
    return profile_action(tool, p)


async def _collect(bus: EventBus) -> list[BaseModel]:
    collected: list[BaseModel] = []

    async def _h(event: BaseModel) -> None:
        collected.append(event)

    bus.subscribe(_h)
    return collected


def _event_types(events: list[BaseModel]) -> list[str]:
    return [getattr(e, "type", type(e).__name__) for e in events]


# --- 1. profile_action：结构化工具映射 ---------------------------------------


def test_profile_read_tools() -> None:
    for tool in ("read_file", "list_dir", "glob", "grep"):
        sem = _sem(tool)
        assert sem.kind is ActionKind.READ
        assert sem.workspace_effect is WorkspaceEffect.NONE
        assert sem.is_verification is False


def test_profile_plan_tools() -> None:
    for tool in ("task_plan", "task_update", "task_list", "task_get", "spawn_agent"):
        sem = _sem(tool)
        assert sem.kind is ActionKind.PLAN
        assert sem.workspace_effect is WorkspaceEffect.NONE
        assert sem.is_verification is False


def test_profile_write_tool() -> None:
    sem = _sem("write_file")
    assert sem.kind is ActionKind.WRITE
    assert sem.workspace_effect is WorkspaceEffect.DEFINITE
    assert sem.is_verification is False


def test_profile_unknown_tool_conservative() -> None:
    for tool in ("mystery", "agent_result", "note_save"):
        sem = _sem(tool)
        assert sem.kind is ActionKind.OTHER
        assert sem.workspace_effect is WorkspaceEffect.POSSIBLE
        assert sem.is_verification is False


# --- 2. bash 黑盒口径：effect 恒 POSSIBLE，唯一保留验证判定 --------------------


def test_bash_effect_is_always_possible() -> None:
    # 黑盒口径拍板（Phase 3 §Q2）：bash 永远不做写盘猜测，一律 POSSIBLE；
    # 已知写命令（rm/mkdir/重定向）也不例外——改动判定只认结构化写工具
    for cmd in ("ls -la", "rm -rf build", "echo hi > out.txt", "git commit -m x"):
        sem = _sem("bash", {"command": cmd})
        assert sem.kind is ActionKind.SHELL, cmd
        assert sem.workspace_effect is WorkspaceEffect.POSSIBLE, cmd


def test_bash_unknown_command_is_possible() -> None:
    sem = _sem("bash", {"command": "somecustomtool --flag value"})
    assert sem.kind is ActionKind.SHELL
    assert sem.workspace_effect is WorkspaceEffect.POSSIBLE
    assert sem.is_verification is False


def test_bash_verification_hints() -> None:
    assert _sem("bash", {"command": "pytest -q"}).is_verification is True
    assert _sem("bash", {"command": "npm test"}).is_verification is True
    assert _sem("bash", {"command": "git status"}).is_verification is False
    assert _sem("bash", {}).is_verification is False


def test_verification_hints_unchanged() -> None:
    # 原样搬移自 activity._VERIFY_HINTS：清单不变，保证验证判定口径不漂移
    assert VERIFICATION_HINTS == (
        "pytest", "unittest", "npm test", "npm run test", "npm run lint",
        "pnpm test", "yarn test", "vitest", "jest", "cargo test", "go test",
        "ruff", "mypy", "pyright", "tsc",
    )


# --- 3. classify_tool presentation 映射（ActionSemantics 本身仍保持独立） --------


def test_classify_tool_maps_bash_by_identity() -> None:
    cases: list[tuple[str, dict[str, object], ActivityKind]] = [
        ("read_file", {}, ActivityKind.EXPLORING),
        ("list_dir", {}, ActivityKind.EXPLORING),
        ("glob", {}, ActivityKind.EXPLORING),
        ("grep", {}, ActivityKind.EXPLORING),
        ("task_plan", {}, ActivityKind.PLANNING),
        ("task_update", {}, ActivityKind.PLANNING),
        ("task_list", {}, ActivityKind.PLANNING),
        ("task_get", {}, ActivityKind.PLANNING),
        ("spawn_agent", {}, ActivityKind.PLANNING),
        ("bash", {"command": "pytest -q"}, ActivityKind.EXECUTING),
        ("bash", {"command": "npm run lint"}, ActivityKind.EXECUTING),
        ("bash", {"command": "ls"}, ActivityKind.EXECUTING),
        ("bash", {}, ActivityKind.EXECUTING),
        ("write_file", {}, ActivityKind.EXECUTING),
        ("mystery_tool", {}, ActivityKind.EXECUTING),
    ]
    for tool, params, expected in cases:
        assert classify_tool(tool, params) is expected, (tool, params)


# --- 4. Observer 改动判定谓词（护栏：判定集合恒等于 {write_file}） --------------


def test_observer_mutation_predicate_equals_legacy_set() -> None:
    inventory = [
        "read_file", "list_dir", "glob", "grep", "write_file", "bash",
        "task_plan", "task_update", "task_list", "task_get", "spawn_agent",
        "agent_result", "note_save", "mystery_tool",
    ]
    mutating = {t for t in inventory if is_structured_mutation(t, {})}
    assert mutating == {"write_file"}


def test_observer_mutation_predicate_ignores_bash() -> None:
    # bash 不进入 Observer 的改动判定（黑盒口径，与语义层/tracker 一致，勿修回）
    assert is_structured_mutation("bash", {"command": "rm -rf build"}) is False


# --- 5. Tracker：失败双维度 + mutate→verify -----------------------------------


def test_tracker_strict_streak_and_dedup() -> None:
    t = ActionSemanticsTracker()
    t.on_tool_started("bash", {"command": "badcmd"}, "u1")
    t.on_tool_finished("u1", ok=False, error_class="runtime_error")
    t.on_tool_finished("u1", ok=False, error_class="runtime_error")  # 同调用重试去重
    assert t.strict_failure_streak() == 1
    t.on_tool_started("bash", {"command": "badcmd"}, "u2")
    t.on_tool_finished("u2", ok=False, error_class="runtime_error")
    assert t.strict_failure_streak() == 2
    t.on_tool_started("read_file", {}, "u3")
    t.on_tool_finished("u3", ok=True, error_class=None)
    assert t.strict_failure_streak() == 0  # 任何成功清零
    assert t.snapshot().total_failures == 2


def test_tracker_signature_history_not_consecutive() -> None:
    t = ActionSemanticsTracker()
    seq = [("bash", "u1"), ("write_file", "u2"), ("bash", "u3")]
    for i, (tool, uid) in enumerate(seq):
        t.on_tool_started(tool, {}, uid)
        t.on_tool_finished(uid, ok=False, error_class="runtime_error")
    hist = t.signature_history()
    assert dict(hist) == {("bash", "runtime_error"): 2, ("write_file", "runtime_error"): 1}
    assert t.strict_failure_streak() == 3  # 无成功打断
    assert t.snapshot().max_same_tool_failure_streak == 1  # 工具交替 → 同工具链不增长


def test_tracker_signature_window_eviction() -> None:
    t = ActionSemanticsTracker(signature_window=2)
    for i, uid in enumerate(("u1", "u2", "u3")):
        t.on_tool_started("bash", {}, uid)
        t.on_tool_finished(uid, ok=False, error_class="runtime_error")
    # 窗口为 2：最早的 u1 已淘汰
    assert dict(t.signature_history()) == {("bash", "runtime_error"): 2}


def test_tracker_mutate_verify_state_machine() -> None:
    t = ActionSemanticsTracker()
    t.on_tool_started("write_file", {}, "u1")
    t.on_tool_finished("u1", ok=True, error_class=None)
    assert t.mutated_without_verify() is True
    t.on_tool_started("bash", {"command": "pytest -q"}, "u2")
    t.on_tool_finished("u2", ok=True, error_class=None)
    assert t.mutated_without_verify() is False
    # 再次改动 → 验证标志重置（验证须在最后一次改动之后）
    t.on_tool_started("write_file", {}, "u3")
    t.on_tool_finished("u3", ok=True, error_class=None)
    assert t.mutated_without_verify() is True
    snap = t.snapshot()
    assert snap.structured_mutations == 2
    assert snap.verification_events == 1


def test_tracker_bash_write_commands_never_dirty() -> None:
    # 口径回归护栏：bash 即使执行写盘命令（rm -rf）也不置 dirty（黑盒口径，勿修回）
    t = ActionSemanticsTracker()
    t.on_tool_started("bash", {"command": "rm -rf build"}, "u1")
    t.on_tool_finished("u1", ok=True, error_class=None)
    snap = t.snapshot()
    assert snap.dirty is False
    assert snap.structured_mutations == 0
    assert t.mutated_without_verify() is False


# 功能：验证 Bash 只有携带真实路径差异时才记录工作区变更
# 设计：观测变更要求验证，但保持结构化写专属计数与验证字段的独立口径
def test_tracker_observed_bash_change_requires_verification(tmp_path: Path) -> None:
    t = ActionSemanticsTracker(workspace=tmp_path)
    t.on_tool_started("bash", {"command": "cp source.py target.py"}, "u1")
    t.on_tool_finished(
        "u1", ok=False, error_class="runtime_error", workspace_changes=["target.py"]
    )
    snapshot = t.snapshot()
    assert snapshot.dirty is True
    assert snapshot.observed_workspace_mutations == 1
    assert snapshot.structured_mutations == 0
    assert snapshot.verified_after_structured_mutation is None
    assert t.mutated_without_verify() is True

    t.on_tool_started("read_file", {"path": "target.py"}, "u2")
    t.on_tool_finished("u2", ok=True, error_class=None)
    assert t.mutated_without_verify() is False
    assert t.snapshot().verified_after_structured_mutation is None


def test_tracker_possible_effect_never_dirty() -> None:
    t = ActionSemanticsTracker()
    t.on_tool_started("bash", {"command": "somecustomtool"}, "u1")
    t.on_tool_finished("u1", ok=True, error_class=None)
    assert t.snapshot().dirty is False
    assert t.mutated_without_verify() is False


def test_tracker_structured_attempts_vs_successes() -> None:
    t = ActionSemanticsTracker()
    # 写失败：尝试计入，结构化成功不计
    t.on_tool_started("write_file", {}, "u1")
    t.on_tool_finished("u1", ok=False, error_class="schema_error")
    snap = t.snapshot()
    assert snap.structured_mutation_attempts == 1
    assert snap.structured_mutations == 0
    assert snap.verified_after_structured_mutation is False
    # 失败后的验证成功 → 与离线 verified_after_edit=True 同口径
    t.on_tool_started("bash", {"command": "pytest -q"}, "u2")
    t.on_tool_finished("u2", ok=True, error_class=None)
    assert t.snapshot().verified_after_structured_mutation is True


def test_tracker_no_structured_attempt_verification_is_none() -> None:
    t = ActionSemanticsTracker()
    t.on_tool_started("bash", {"command": "pytest -q"}, "u1")
    t.on_tool_finished("u1", ok=True, error_class=None)
    snap = t.snapshot()
    assert snap.verification_events == 1
    assert snap.verified_after_structured_mutation is None  # 无结构化尝试 → 不适用


def test_tracker_finish_notified_and_unknown_uid_ignored() -> None:
    t = ActionSemanticsTracker()
    t.on_tool_finished("ghost", ok=False, error_class="runtime_error")  # 未知调用防御性忽略
    assert t.strict_failure_streak() == 0
    t.note_run_finishing()
    assert t.snapshot().finish_notified is True


# --- 6. Loop 等价性测试（tracker 启用与否：messages + 事件完全等价） ------------


class _StubTool(BaseTool):
    """按构造参数决定成败的桩工具；不触真实 shell/文件系统。"""

    def __init__(self, name: str, *, fail: bool = False, error_type: str = "runtime_error"):
        self.name = name
        self.description = f"stub tool {name}"
        self.input_schema = {"type": "object", "properties": {}}
        self._fail = fail
        self._error_type = error_type

    async def invoke(self, params: dict[str, object]) -> ToolResult:
        if self._fail:
            return ToolResult(content="boom", is_error=True, error_type=self._error_type)
        return ToolResult(content="ok")


class _ScriptedProvider:
    """按脚本顺序返回响应（与生产 chat 签名一致）。"""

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


def _tc(name: str, inp: dict[str, object], uid: str) -> ToolCallBlock:
    return ToolCallBlock(id=uid, name=name, input=inp)


def _equivalence_script() -> list[LlmResponse]:
    """验证 → 失败 → 改动 → 再验证 → 结束：覆盖 tracker 的全部记录路径。"""
    return [
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("bash", {"command": "pytest -q"}, "u1")]),
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("stub_fail", {}, "u2")]),
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", {"path": "a.txt", "content": "x"}, "u3")]),
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("bash", {"command": "pytest -q"}, "u4")]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ]


def _build_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(_StubTool("bash"))
    registry.register(_StubTool("stub_fail", fail=True))
    registry.register(_StubTool("write_file"))
    return registry


def _messages_ser(context: ExecutionContext) -> list[Any]:
    return json.loads(json.dumps(context.messages, default=str))


async def test_loop_equivalence_with_and_without_tracker(tmp_path: Path) -> None:
    results: list[tuple[list[Any], list[str], ActionSemanticsTracker | None]] = []
    for enabled in (False, True):
        bus = EventBus()
        events = await _collect(bus)
        tracker = ActionSemanticsTracker() if enabled else None
        loop = AgentLoop(
            _ScriptedProvider(_equivalence_script()), _build_registry(), bus,  # type: ignore[arg-type]
            semantics_tracker=tracker,
        )
        context = ExecutionContext(run_id="r1", goal="g", max_steps=10)
        await loop.run(context)
        assert context.status == "success"
        results.append((_messages_ser(context), _event_types(events), tracker))

    messages_off, types_off, _ = results[0]
    messages_on, types_on, tracker_on = results[1]
    # ① messages 必须等价
    assert messages_on == messages_off
    # ② 既有行为事件必须等价（loop 层不产生 snapshot；一并防御未来回归）
    assert types_on == types_off
    assert "semantics.snapshot" not in types_on
    # ③ tracker 确实记录到了语义状态（验证成功、失败链、改动）
    assert tracker_on is not None
    snap = tracker_on.snapshot()
    assert snap.verification_events == 2
    assert snap.total_failures == 1
    assert snap.dirty is True
    assert snap.finish_notified is True


# --- 7. Runner 级：semantics.snapshot 旁路事件 --------------------------------


async def test_runner_publishes_snapshot_once_after_run_finished(tmp_path: Path) -> None:
    bus = EventBus()
    events = await _collect(bus)
    runner = AgentRunner(
        KamaConfig(), bus=bus, provider=_ScriptedProvider([LlmResponse(stop_reason="end_turn", text="done")]),
        runs_dir=tmp_path,
    )
    outcome = await runner.run_and_capture("goal", run_id="r1")
    assert outcome.status == "success"
    types = _event_types(events)
    assert types.count("semantics.snapshot") == 1
    # 快照发布在 run.finished 之前：不改变原始事件相对次序（run.finished 仍是末尾）
    assert types.index("semantics.snapshot") < types.index("run.finished")
    snap_event = next(e for e in events if isinstance(e, SemanticsSnapshotEvent))
    assert snap_event.run_id == "r1"
    assert snap_event.snapshot.finish_notified is True
    assert snap_event.snapshot.dirty is False  # 纯回答 run：无改动
    # 快照事件随 events.jsonl 落盘
    lines = (tmp_path / "r1" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert any('"semantics.snapshot"' in ln for ln in lines)


async def test_runner_disabled_tracker_emits_no_snapshot(tmp_path: Path) -> None:
    bus = EventBus()
    events = await _collect(bus)
    cfg = KamaConfig()
    cfg.actions.enabled = False
    runner = AgentRunner(
        cfg, bus=bus, provider=_ScriptedProvider([LlmResponse(stop_reason="end_turn", text="done")]),
        runs_dir=tmp_path,
    )
    await runner.run_and_capture("goal")
    assert "semantics.snapshot" not in _event_types(events)
