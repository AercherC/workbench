"""
Agent 行为观测层单元测试。

职责：验证 Observer 的三类行为诊断（重复失败 / 失败恢复 / 提前结束）判定准确，边界不误报，
      且挂载观测器后不改变既有事件流与 Agent 行为（KamaEval baseline 不受影响）。
架构位置：位于测试层，不参与生产运行；用于约束 observer 模块的公开行为和回归边界。
主要流程：先直接喂原始事件做表驱动断言，再用真实 EventBus / AgentLoop / EventWriter 验证旁路隔离与落盘。
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import BaseModel

from kama_claude.core.bus.events import (
    RunFinishedEvent,
    RunStartedEvent,
    StepFinishedEvent,
    StepStartedEvent,
    ToolCallFailedEvent,
    ToolCallFinishedEvent,
    ToolCallStartedEvent,
)
from kama_claude.core.config import KamaConfig
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.events.observer import (
    DEFAULT_REPEAT_THRESHOLD,
    AgentObserverEvent,
    DiagnosticKind,
    Observer,
    ObserverDiagnostics,
    Severity,
)
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import AgentLoop
from kama_claude.core.runner import AgentRunner
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore
from kama_claude.core.tools import invocation
from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.registry import ToolRegistry

# --- helpers -----------------------------------------------------------------


def _started(tool_name: str, tool_use_id: str = "u0", **params: object) -> ToolCallStartedEvent:
    """构造一条 tool.call_started 原始事件。"""
    return ToolCallStartedEvent(
        run_id="r1", tool_use_id=tool_use_id, tool_name=tool_name, params=dict(params), ts="t"
    )


def _finished(tool_name: str, tool_use_id: str = "u0") -> ToolCallFinishedEvent:
    """构造一条工具调用成功的 tool.call_finished 原始事件。"""
    return ToolCallFinishedEvent(
        run_id="r1", tool_use_id=tool_use_id, tool_name=tool_name, elapsed_ms=1, output="ok", ts="t"
    )


def _failed(
    tool_name: str = "bash",
    tool_use_id: str = "u0",
    error_class: str = "runtime_error",
    workspace_changes: list[str] | None = None,
) -> ToolCallFailedEvent:
    """构造一条 tool.call_failed 原始事件。"""
    return ToolCallFailedEvent(
        run_id="r1",
        tool_use_id=tool_use_id,
        tool_name=tool_name,
        error_class=error_class,
        error_message="boom",
        elapsed_ms=1,
        workspace_changes=workspace_changes,
        ts="t",
    )


def _finish(status: str = "success", steps: int = 1) -> RunFinishedEvent:
    """构造一条 run.finished 原始事件。"""
    return RunFinishedEvent(run_id="r1", status=status, steps=steps, ts="t")


def _warnings(diagnostics: list[AgentObserverEvent]) -> list[str]:
    """取出诊断列表的 warning 序列，便于整体比对。"""
    return [d.diagnostics.warning.value for d in diagnostics]


def _first(diagnostics: list[AgentObserverEvent], kind: DiagnosticKind) -> AgentObserverEvent:
    """取出指定类型的第一条诊断，不存在则断言失败。"""
    for d in diagnostics:
        if d.diagnostics.warning is kind:
            return d
    raise AssertionError(f"未产出 {kind} 诊断：{_warnings(diagnostics)}")


def _collect(bus: EventBus) -> list[BaseModel]:
    """订阅 bus 并收集事件，用于断言旁路产出。"""
    collected: list[BaseModel] = []

    async def _h(e: BaseModel) -> None:
        collected.append(e)

    bus.subscribe(_h)
    return collected


def _types(events: list[BaseModel]) -> list[str]:
    """取出事件列表的 type 序列。"""
    return [str(getattr(e, "type", "")) for e in events]


async def _feed(observer: Observer, events: list[BaseModel]) -> list[AgentObserverEvent]:
    """把一串原始事件依次喂给观测器，汇总所有诊断。"""
    out: list[AgentObserverEvent] = []
    for event in events:
        out.extend(observer.observe(event))
    return out


# --- 1. 重复失败检测 ----------------------------------------------------------


# 功能：验证需求给出的基准样例——同一工具以同一错误类型连续失败 3 次即产出 repeated_failure
# 设计：用 3 个不同的 tool_use_id 表示 3 次独立失败调用（同一次调用的重试见下一条用例），
#       并同时断言 count/tool/error_class 三个指标，确保诊断可定位而不只是一个布尔
async def test_repeated_failure_detected_at_threshold() -> None:
    observer = Observer(EventBus())
    diagnostics = await _feed(
        observer,
        [_failed(tool_use_id=f"u{i}") for i in range(DEFAULT_REPEAT_THRESHOLD)],
    )

    assert _warnings(diagnostics) == ["repeated_failure"]
    metrics = diagnostics[0].diagnostics.metrics
    assert metrics["count"] == DEFAULT_REPEAT_THRESHOLD
    assert metrics["tool"] == "bash"
    assert metrics["error_class"] == "runtime_error"


# 功能：验证未达阈值不报警（前两次失败必须保持静默）
# 设计：只喂 threshold-1 条失败，断言产出为空——锁定">= 3 次"这一门槛，防止把偶发失败误报成模式
async def test_repeated_failure_silent_below_threshold() -> None:
    observer = Observer(EventBus())
    diagnostics = await _feed(
        observer, [_failed(tool_use_id=f"u{i}") for i in range(DEFAULT_REPEAT_THRESHOLD - 1)]
    )
    assert diagnostics == []


# 功能：验证同一次工具调用内部的多次重试只算"一次失败"（精度关键）
# 设计：invoke_tool 对可重试错误最多发布 3 条共享同一 tool_use_id 的 tool.call_failed，
#       若不按调用去重，一次调用就会被误判为"连续失败 3 次"——这条用例把这个假阳性钉死
async def test_retry_events_of_single_call_do_not_trigger() -> None:
    observer = Observer(EventBus())
    diagnostics = await _feed(observer, [_failed(tool_use_id="same") for _ in range(3)])
    assert diagnostics == []


# 功能：验证"已越过阈值后，同一调用的重试事件不会重复上报"
# 设计：先凑满 3 次独立失败触发一次上报，再补喂同 uid 的重试事件，断言仍只有 1 条诊断；
#       这是真实链路（3 次失败调用各自带 2 次重试）最容易出现的重复告警
async def test_retry_events_after_threshold_do_not_duplicate_report() -> None:
    observer = Observer(EventBus())
    first = await _feed(observer, [_failed(tool_use_id=f"u{i}") for i in range(3)])
    again = await _feed(observer, [_failed(tool_use_id="u2"), _failed(tool_use_id="u1")])

    assert _warnings(first) == ["repeated_failure"]
    assert again == []


# 功能：验证换工具或换错误类型都会中断"连续失败"链，重新计数
# 设计：两种中断条件各测一次，确认键是 (tool, error_class) 二元组；避免把互不相关的问题串成一条长链
async def test_streak_resets_when_tool_or_error_changes() -> None:
    observer = Observer(EventBus())
    assert await _feed(observer, [_failed(tool_use_id="a1"), _failed(tool_use_id="a2")]) == []
    # 换工具：链断裂，需重新累积
    assert await _feed(observer, [_failed(tool_name="read_file", tool_use_id="b1")]) == []
    # 换错误类型：同样断裂
    assert await _feed(observer, [_failed(tool_use_id="c1", error_class="timeout")]) == []


# 功能：验证成功调用会打断连续失败链
# 设计：连失败 2 次 → 成功 1 次 → 再失败 1 次，总共只有 1 次连续失败，必须静默；防止跨成功的失败被累计
async def test_success_breaks_failure_streak() -> None:
    observer = Observer(EventBus())
    diagnostics = await _feed(
        observer,
        [
            _failed(tool_use_id="a1"),
            _failed(tool_use_id="a2"),
            _finished("bash", "a2"),
            _failed(tool_use_id="a3"),
        ],
    )
    # 第 3 次失败只产出一条 recovery_success（见恢复检测），不应产出 repeated_failure
    assert "repeated_failure" not in _warnings(diagnostics)


# 功能：验证长链失败在阈值整数倍处上报且严重度升级
# 设计：喂 6 次失败，断言在 3 与 6 各上报一次、count 递增为 3/6，且 6 次时 severity 升为 high；
#       这直接对应 CTX02"重复失败 12 次"的现场——既能升级告警又不逐条刷屏
async def test_repeated_failure_reports_at_threshold_multiples() -> None:
    observer = Observer(EventBus())
    diagnostics = await _feed(observer, [_failed(tool_use_id=f"u{i}") for i in range(6)])

    assert _warnings(diagnostics) == ["repeated_failure", "repeated_failure"]
    assert [d.diagnostics.metrics["count"] for d in diagnostics] == [3, 6]
    assert [d.diagnostics.severity for d in diagnostics] == [Severity.MEDIUM, Severity.HIGH]


# --- 2. 失败恢复检测 ----------------------------------------------------------


# 功能：验证需求给出的基准样例——失败后出现成功调用即产出 recovery_success=true
# 设计：断言 recovery_success 标记与 recovery_attempts 次数，两者共同支撑 Eval 的 recovery_rate 指标
async def test_recovery_detected_after_failure() -> None:
    observer = Observer(EventBus())
    observer.observe(_failed(tool_use_id="u1"))
    diagnostics = observer.observe(_finished("bash", "u1"))

    assert _warnings(diagnostics) == ["recovery_success"]
    metrics = diagnostics[0].diagnostics.metrics
    assert metrics["recovery_success"] is True
    assert metrics["recovery_attempts"] == 1
    assert metrics["recovered_by"] == "bash"


# 功能：验证 recovery_attempts 统计的是"失败调用数"而非"失败事件数"
# 设计：同一次调用重试 3 次后成功，attempts 必须是 1；若不按调用去重，这里会虚报成 3
async def test_recovery_attempts_dedupe_retries_of_same_call() -> None:
    observer = Observer(EventBus())
    await _feed(observer, [_failed(tool_use_id="u1") for _ in range(3)])
    diagnostics = observer.observe(_finished("bash", "u1"))

    assert diagnostics[0].diagnostics.metrics["recovery_attempts"] == 1


# 功能：验证连续失败多次后恢复，attempts 反映真正的失败调用次数
# 设计：两次独立失败（不同 uid）后成功，断言 attempts==2，并把失败过的工具名一并带回，便于定位问题源
async def test_recovery_attempts_counts_distinct_failed_calls() -> None:
    observer = Observer(EventBus())
    observer.observe(_failed(tool_name="bash", tool_use_id="u1"))
    observer.observe(_failed(tool_name="read_file", tool_use_id="u2"))
    diagnostics = observer.observe(_finished("bash", "u3"))

    metrics = diagnostics[0].diagnostics.metrics
    assert metrics["recovery_attempts"] == 2
    assert metrics["failed_tools"] == ["bash", "read_file"]


# 功能：验证一路成功时不会产出恢复诊断（无失败即无恢复）
# 设计：只喂成功事件，断言为空；这是"正常执行无 warning"要求中恢复分支的负向边界
async def test_no_recovery_without_failure() -> None:
    observer = Observer(EventBus())
    observer.observe(_started("read_file", "u1", path="a.py"))
    assert observer.observe(_finished("read_file", "u1")) == []


# --- 3. 提前结束检测 ----------------------------------------------------------


# 功能：验证"改动过文件却从未验证"的成功 run 被判为 possible_early_stop
# 设计：write_file 成功 → 直接 run.finished(success)，断言 missing_verification=true 并回传步数与改动次数；
#       这正对应 PLN03"只做完前几项就收工"的现场
async def test_early_stop_detected_without_verification() -> None:
    observer = Observer(EventBus())
    observer.observe(_started("write_file", "u1", path="a.py"))
    observer.observe(_finished("write_file", "u1"))
    diagnostics = observer.observe(_finish(status="success", steps=2))

    assert _warnings(diagnostics) == ["possible_early_stop"]
    metrics = diagnostics[0].diagnostics.metrics
    assert metrics["missing_verification"] is True
    assert metrics["mutating_actions"] == 1
    assert metrics["steps"] == 2


# 功能：Observer 与 Tracker 共享 contextual read-back 口径，不把同路径成功读取报成提前结束
# 设计：直接喂 Observer 的本地 Tracker，写入用相对路径、读取用绝对路径，模拟真实事件顺序；
#       若 Observer 仍只看静态 read_file 语义，会错误产出 possible_early_stop
async def test_same_path_readback_does_not_report_possible_early_stop(tmp_path: Path) -> None:
    observer = Observer(EventBus(), workspace=tmp_path)
    observer.observe(_started("write_file", "u1", path=".\\value.txt"))
    observer.observe(_finished("write_file", "u1"))
    observer.observe(_started("read_file", "u2", path=str(tmp_path / "value.txt")))
    observer.observe(_finished("read_file", "u2"))

    assert observer.observe(_finish(status="success", steps=3)) == []


# 功能：不同路径的成功读取不能替代被修改文件的验证，Observer 仍需报告 possible_early_stop
# 设计：固定 A 写入、B 读取的反例，证明验证事实来自 Tracker 的路径集合而非“曾经读过文件”标志
async def test_different_path_readback_still_reports_possible_early_stop(tmp_path: Path) -> None:
    observer = Observer(EventBus(), workspace=tmp_path)
    observer.observe(_started("write_file", "u1", path="a.py"))
    observer.observe(_finished("write_file", "u1"))
    observer.observe(_started("read_file", "u2", path="b.py"))
    observer.observe(_finished("read_file", "u2"))

    diagnostics = observer.observe(_finish(status="success", steps=3))

    assert _warnings(diagnostics) == ["possible_early_stop"]


# 功能：验证需求给出的基准样例——"探索 + 改动 + 跑测试 + 收工"的正常链路不产出任何 warning
# 设计：pytest 步按真实事件形态表达（bash + command 含 pytest），与活动层的验证判定同源；
#       同时覆盖"有过验证即不算提前结束"这条豁免
async def test_normal_run_produces_no_warning() -> None:
    observer = Observer(EventBus())
    diagnostics: list[AgentObserverEvent] = []
    diagnostics += await _feed(observer, [_started("read_file", "u1", path="a.py")])
    diagnostics += await _feed(observer, [_finished("read_file", "u1")])
    diagnostics += await _feed(observer, [_started("write_file", "u2", path="b.py")])
    diagnostics += await _feed(observer, [_finished("write_file", "u2")])
    diagnostics += await _feed(observer, [_started("bash", "u3", command="pytest -q")])
    diagnostics += await _feed(observer, [_finished("bash", "u3")])
    diagnostics += await _feed(observer, [_finish(status="success", steps=4)])

    assert diagnostics == []


# 功能：验证纯问答（没有改动任何东西）的 run 不会被误判为提前结束
# 设计：只有 run.started + run.finished，mutating_actions==0，断言为空；防止把日常对话刷成告警
async def test_early_stop_not_reported_for_readonly_run() -> None:
    observer = Observer(EventBus())
    observer.observe(RunStartedEvent(run_id="r1", goal="只回复你好", ts="t"))
    assert observer.observe(_finish(status="success", steps=1)) == []


# 功能：验证失败的 run 不被判为提前结束（那是另一个问题，不该混为一谈）
# 设计：write_file 后 run.finished(failed)，断言为空；把"提前收工"限定在成功终止语义内更精确
async def test_early_stop_not_reported_for_failed_run() -> None:
    observer = Observer(EventBus())
    observer.observe(_started("write_file", "u1", path="a.py"))
    assert observer.observe(_finish(status="failed", steps=5)) == []


# 功能：验证只读探索 + 收工（未改动）也不触发提前结束
# 设计：read_file 成功 → run.finished(success)，mutating_actions 仍为 0，作为改动门槛的负向边界
async def test_early_stop_not_reported_when_nothing_mutated() -> None:
    observer = Observer(EventBus())
    observer.observe(_started("read_file", "u1", path="a.py"))
    observer.observe(_finished("read_file", "u1"))
    assert observer.observe(_finish(status="success", steps=2)) == []


# 功能：验证 min_mutations 门槛可配置，改动次数不足时不报
# 设计：要求至少 2 次改动，只改 1 次即收工 → 静默；确认检测器不是写死 1 次
async def test_early_stop_respects_min_mutations() -> None:
    observer = Observer(EventBus(), min_mutations=2)
    observer.observe(_started("write_file", "u1", path="a.py"))
    assert observer.observe(_finish(status="success", steps=1)) == []


# 功能：验证只读的 bash 不会被当成"改动过文件"——真实校准暴露的头号误报
# 设计：修复前 _on_action 用 activity.classify_tool 判改动，把每个非验证的 bash 都算成 EXECUTING，
#       导致"报告 workspace 并列目录"这类纯只读任务被报 possible_early_stop。
#       这里逐个固定只读命令形态，要求一律静默；命令文本取自两次真实 run 的 tool.call_started。
@pytest.mark.parametrize(
    "command",
    [
        "pwd",
        "ls -la",
        'find . -name "path_guard.py" 2>/dev/null; echo "---"; pwd; ls',
        'grep -n "" path_guard.py | head -50; git status --porcelain 2>&1 | head',
        "cat -n path_guard.py",
        "python -V 2>&1; where python 2>&1",
        "python -B -c \"import sys; sys.path.insert(0,'.'); print(1 > 0)\"",
    ],
)
async def test_early_stop_not_reported_for_readonly_bash(command: str) -> None:
    observer = Observer(EventBus())
    observer.observe(_started("bash", "u1", command=command))
    observer.observe(_finished("bash", "u1"))
    assert observer.observe(_finish(status="success", steps=2)) == []


# 功能：验证 mutating_actions 只统计真正写工作区的工具，bash 一律不计
# 设计：用默认门槛（1）让诊断真的产出，再从公开 metrics 断言计数为 1 而非 5；
#       顺带锁定"bash 写盘不计入"这一已声明漏报——不要在没有更好判据前把它改回去
async def test_mutating_actions_counts_only_workspace_writers() -> None:
    observer = Observer(EventBus())
    observer.observe(_started("write_file", "u1", path="a.py"))
    observer.observe(_started("bash", "u2", command="echo hi > a.py"))  # 写盘但走 bash → 刻意不计
    observer.observe(_started("bash", "u3", command="pwd"))
    observer.observe(_started("note_save", "u4", content="x"))  # 写会话笔记，非工作区
    observer.observe(_started("task_plan", "u5", title="x"))  # 记账，非工作区
    observer.observe(_started("read_file", "u6", path="a.py"))
    diagnostics = observer.observe(_finish(status="success", steps=6))

    assert _warnings(diagnostics) == ["possible_early_stop"]
    assert diagnostics[0].diagnostics.metrics["mutating_actions"] == 1


# 功能：验证失败 Bash 的已观测文件差异计入一次 mutation
# 设计：重复投递同一 tool_use_id 的失败事件，锁定重放去重与部分副作用口径
async def test_observed_bash_mutation_is_counted_once_per_call() -> None:
    observer = Observer(EventBus())
    observer.observe(_started("bash", "copy-1", command="cp source.py target.py"))
    observer.observe(_failed(tool_use_id="copy-1", workspace_changes=["target.py"]))
    observer.observe(_failed(tool_use_id="copy-1", workspace_changes=["target.py"]))

    diagnostics = observer.observe(_finish(status="success", steps=2))

    assert _warnings(diagnostics) == ["possible_early_stop"]
    assert diagnostics[0].diagnostics.metrics["mutating_actions"] == 1


# --- 4. 事件契约与旁路隔离 ----------------------------------------------------


# 功能：验证诊断事件恰好暴露需求规定的字段，且指标可被 JSON 序列化（跨进程广播的前提）
# 设计：断言 diagnostics 的字段集合与事件 type 字面量，防止后续顺手加入模型内部字段破坏契约
async def test_observer_event_shape_matches_contract() -> None:
    observer = Observer(EventBus())
    diagnostics = await _feed(observer, [_failed(tool_use_id=f"u{i}") for i in range(3)])
    event = diagnostics[0]

    assert event.type == "agent.observer"
    assert event.run_id == "r1"
    assert set(ObserverDiagnostics.model_fields) == {"warning", "severity", "metrics"}
    # 能被序列化并还原，说明可直接作为 IPC 事件对外广播
    restored = AgentObserverEvent.model_validate_json(event.model_dump_json())
    assert restored.diagnostics.warning is DiagnosticKind.REPEATED_FAILURE


# 功能：验证 observe 不翻译自身产物，因此不存在无限递归
# 设计：直接喂 agent.observer，断言返回空；若缺少类型白名单，挂在总线上会递归爆栈
async def test_observer_does_not_observe_its_own_event() -> None:
    observer = Observer(EventBus())
    own = AgentObserverEvent(
        run_id="r1",
        diagnostics=ObserverDiagnostics(
            warning=DiagnosticKind.REPEATED_FAILURE, severity=Severity.MEDIUM
        ),
    )
    assert observer.observe(own) == []


# 功能：验证挂在真实总线上时，诊断以"原始事件在前、诊断事件在后"的顺序旁路追加
# 设计：订阅收集器后连发 3 条失败事件，断言事件序列尾部恰为一条 agent.observer，确认只追加不改序
async def test_observer_appends_diagnostics_to_bus() -> None:
    bus = EventBus()
    collected = _collect(bus)
    Observer(bus).subscribe()

    for i in range(3):
        await bus.publish(_failed(tool_use_id=f"u{i}"))

    assert _types(collected) == [
        "tool.call_failed",
        "tool.call_failed",
        "tool.call_failed",
        "agent.observer",
    ]


# 功能：回归验证——挂载观测器不改变既有事件流的内容与顺序（旁路隔离）
# 设计：同一条事件序列分别灌入"无观测器"与"有观测器"两条总线，过滤掉新增诊断后逐项比对，证明零侵入
async def test_observer_does_not_alter_existing_event_stream() -> None:
    events: list[BaseModel] = [
        RunStartedEvent(run_id="r1", goal="g", ts="t"),
        StepStartedEvent(run_id="r1", step=1, ts="t"),
        _started("read_file", "u1", path="a.py"),
        _finished("read_file", "u1"),
        StepFinishedEvent(run_id="r1", step=1, ts="t"),
        _finish(status="success", steps=1),
    ]

    plain_bus = EventBus()
    plain = _collect(plain_bus)
    for event in events:
        await plain_bus.publish(event)

    wired_bus = EventBus()
    wired = _collect(wired_bus)
    Observer(wired_bus).subscribe()
    for event in events:
        await wired_bus.publish(event)

    assert [t for t in _types(wired) if t != "agent.observer"] == _types(plain)





# --- 5. 回归：真实 AgentLoop 行为与工具调用次数 --------------------------------


_TOOL_CALLS: list[str] = []


class _EchoTool(BaseTool):
    """回显工具，用于验证挂载观测器后 Agent 行为与工具调用次数均不变化。"""

    name = "echo"
    description = "Echoes msg"
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {"msg": {"type": "string"}},
        "required": ["msg"],
    }

    async def invoke(self, params: dict[str, object]) -> ToolResult:
        """记录调用并回显内容。"""
        _TOOL_CALLS.append(str(params["msg"]))
        return ToolResult(content=str(params["msg"]))


class _MockProvider:
    """按顺序返回预置模型响应，隔离真实网络调用。"""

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
        """返回下一条预置响应。"""
        return next(self._responses)


def _tc(name: str, uid: str, inp: dict[str, object] | None = None) -> ToolCallBlock:
    """构造一个工具调用块。"""
    return ToolCallBlock(id=uid, name=name, input=inp if inp is not None else {"msg": "hi"})


# 功能：回归验证——在观测器挂载的情况下，真实 AgentLoop 的终态、步数与工具调用次数与改造前一致
# 设计：用真实 AgentLoop + 真实注册表跑"调工具→收尾"，断言工具恰好被调用一次；
#       一次性覆盖需求要求的三项回归（Agent 行为不变 / 调用次数不变 / 观测器生效）
async def test_loop_behaviour_unchanged_with_observer() -> None:
    _TOOL_CALLS.clear()
    bus = EventBus()
    Observer(bus).subscribe()
    provider = _MockProvider(
        [
            LlmResponse(stop_reason="tool_use", tool_calls=[_tc("echo", "t1")]),
            LlmResponse(stop_reason="end_turn", text="done"),
        ]
    )
    registry = ToolRegistry()
    registry.register(_EchoTool())
    loop = AgentLoop(provider, registry, bus)  # type: ignore[arg-type]
    ctx = ExecutionContext(run_id="r1", goal="g", max_steps=5)

    await loop.run(ctx)

    assert ctx.status == "success"
    assert ctx.step == 2
    assert _TOOL_CALLS == ["hi"]


# --- 6. 端到端：真实 AgentRunner 管线（与 KamaEval worker 同构，不调 LLM） -------


def _read_call(path: str, uid: str) -> LlmResponse:
    """构造一次 read_file 工具调用响应。"""
    return LlmResponse(
        stop_reason="tool_use",
        tool_calls=[ToolCallBlock(id=uid, name="read_file", input={"path": path})],
    )


def _end(text: str) -> LlmResponse:
    """构造一次收尾响应。"""
    return LlmResponse(stop_reason="end_turn", text=text)


async def _run_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    responses: list[LlmResponse],
    *,
    with_observer: bool,
    extra_files: dict[str, str] | None = None,
) -> list[dict[str, object]]:
    """复刻 KamaEval worker 的接线方式跑一次真实 AgentRunner，返回 events.jsonl 的行。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    for rel, content in (extra_files or {}).items():
        (ws / rel).write_text(content, encoding="utf-8")
    # read_file 按相对路径解析，故把 cwd 切到隔离 workspace（与 worker 子进程一致）
    monkeypatch.chdir(ws)

    config = KamaConfig()
    config.agent.max_steps = 10
    store = SessionStore(ws / ".eval_sessions")
    bus = EventBus()
    if with_observer:
        Observer(bus).subscribe()
    runner = AgentRunner(
        config, bus=bus, provider=_MockProvider(responses), permission_manager=None
    )

    sid = f"sess-{uuid.uuid4().hex[:12]}"
    now = datetime.now(UTC).isoformat()
    session = Session(
        id=sid,
        mode="one_shot",
        status="active",
        title="observer-e2e",
        created_at=now,
        updated_at=now,
    )
    store.write_meta(session)
    run_id = "run-0001"

    await runner.run_and_capture("goal", run_id=run_id, session=session, store=store)

    path = store.runs_dir(sid) / run_id / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# 功能：端到端验证——真实 AgentRunner 管线上重复失败与失败恢复都被识别并落盘
# 设计：用真实内置 read_file 读不存在的文件稳定制造 runtime_error（每次调用内部重试 3 次），
#       连做 3 次后再成功读到一个真实文件。断言 repeated_failure.count==3（证明重试去重成立，
#       而不是把 9 条失败事件算成 9 次），随后产出 recovery_success.recovery_attempts==3。
#       全程使用 mock provider，不需要任何 LLM 凭据，也不会产生真实调用。
async def test_observer_diagnostics_over_real_runner(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(invocation, "_RETRY_BASE_S", 0.0)
    lines = await _run_pipeline(
        monkeypatch,
        tmp_path,
        [
            _read_call("missing.txt", "t1"),
            _read_call("missing.txt", "t2"),
            _read_call("missing.txt", "t3"),
            _read_call("ok.txt", "t4"),
            _end("done"),
        ],
        with_observer=True,
        extra_files={"ok.txt": "hello\n"},
    )

    observer_lines = [e for e in lines if e["type"] == "agent.observer"]
    warnings = [e["diagnostics"]["warning"] for e in observer_lines]
    assert "repeated_failure" in warnings
    assert "recovery_success" in warnings

    repeated = next(e for e in observer_lines if e["diagnostics"]["warning"] == "repeated_failure")
    assert repeated["diagnostics"]["metrics"]["count"] == 3
    assert repeated["diagnostics"]["metrics"]["tool"] == "read_file"
    assert repeated["diagnostics"]["metrics"]["error_class"] == "runtime_error"
    assert repeated["diagnostics"]["severity"] == "medium"

    recovery = next(e for e in observer_lines if e["diagnostics"]["warning"] == "recovery_success")
    assert recovery["diagnostics"]["metrics"]["recovery_success"] is True
    assert recovery["diagnostics"]["metrics"]["recovery_attempts"] == 3

    # 纯只读 run（read_file 不修改任何东西）不应被判为提前结束
    assert "possible_early_stop" not in warnings

    # 原始事件一条不少地照旧落盘且相对次序不变，证明旁路只做追加
    raw_types = [str(e["type"]) for e in lines if e["type"] != "agent.observer"]
    assert raw_types[0] == "run.started"
    assert raw_types[-1] == "run.finished"
    assert raw_types.count("tool.call_started") == 4
    # 3 次失败调用各 1 条（runtime_error 是确定性失败，invoke_tool 不再重试）
    assert raw_types.count("tool.call_failed") == 3


# 功能：对照实验——同一管线不挂观测器时 events.jsonl 里没有任何 agent.observer
# 设计：与上一条同构但跳过 subscribe，断言产出为 0。这正是 KamaEval（直接使用 AgentRunner
#       自带 bus）不受本改造影响的依据，把"Eval baseline 不变化"从口头承诺变成可执行断言
async def test_no_observer_events_over_real_runner_without_observer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(invocation, "_RETRY_BASE_S", 0.0)
    lines = await _run_pipeline(
        monkeypatch,
        tmp_path,
        [_read_call("missing.txt", "t1"), _read_call("missing.txt", "t2"), _end("done")],
        with_observer=False,
    )

    assert [e for e in lines if e["type"] == "agent.observer"] == []
    assert "tool.call_failed" in [str(e["type"]) for e in lines]
