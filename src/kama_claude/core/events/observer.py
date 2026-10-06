"""
Agent 行为观测层（Observer Layer）。

职责：只读订阅运行事件，用确定性规则识别异常行为模式，产出 agent.observer 诊断事件与行为指标。
架构位置：位于可观测性基础设施层，与 ActivityTranslator 并列挂在 EventBus 上，不参与 Agent 决策。
主要流程：订阅原始事件 → 按 run 维护失败/恢复/验证状态 → 在命中规则时旁路发布诊断事件。

设计边界（本层刻意不做的四件事）：
1. 不改变 Agent 决策：不写回 context、不注入提示、不触碰 loop / tool / permission / session；
2. 不消费 agent.activity，只吃原始事件——因此不依赖 ActivityTranslator 是否挂载，
   订阅顺序也不会影响正确性（"验证"与"是否改动过工作区"判定均从
   core/actions.profile_action 的语义画像派生，避免多套标准）；
3. 不改变既有事件协议：诊断一律以新增的 agent.observer 事件旁路发布；
4. 不修改 KamaEval Grader：只提供行为指标，评级逻辑保持原样。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from kama_claude.core.actions.semantics import ActionKind, profile_action
from kama_claude.core.actions.tracker import ActionSemanticsTracker
from kama_claude.core.bus.events import (
    RunFinishedEvent,
    RunStartedEvent,
    ToolCallFailedEvent,
    ToolCallFinishedEvent,
    ToolCallStartedEvent,
)
from kama_claude.core.events.bus import EventBus
from kama_claude.core.tools.errors import is_control_outcome

# 连续失败达到该次数时判定为 repeated_failure；再按该值的整数倍继续上报（见 Observer._on_failure）
DEFAULT_REPEAT_THRESHOLD: int = 3


# "是否改动过工作区"的派生判定谓词（Phase 3 起从语义画像派生，替代旧 _MUTATING_TOOLS 表）。
#
# 口径锁死：只有**结构化写工具**（语义画像 kind == WRITE，当前即 write_file）才算改动。
# 刻意不消费 bash 的 WorkspaceEffect（哪怕剖析为 DEFINITE）——校准结论不回退：
# - activity 的 EXECUTING 是**阶段显示**语义，把每一个非验证的 bash 都算进去
#   （`pwd`、`cat`、`grep` 一律显示"正在修改文件"），拿它当"是否改动过"会把只读任务
#   全判成改动过——真实校准里 2/2 只读 run 被误报，合成用例精度仅 1/7；
# - 命令字符串判写盘误报率过高（`2>/dev/null` 与 `2>&1` 都含 `>`，
#   连 `python -c "print(1 > 0)"` 也会命中）。宁可接受"bash 写盘不计入"这一已声明的
#   漏报，也不要让整条诊断被误报淹没（见 tests/unit/test_observer.py 对应回归用例）。
#
# 护栏：本谓词的判定集合必须恒等于旧 _MUTATING_TOOLS = {"write_file"}
# （tests/unit/test_action_semantics.py 锁定）。
def is_structured_mutation(tool_name: str, params: Mapping[str, object]) -> bool:
    """判断该工具调用是否为"结构化写工作区"（Observer 的改动判定唯一口径）。"""
    return profile_action(tool_name, params).kind is ActionKind.WRITE


class DiagnosticKind(StrEnum):
    """观测层可产出的诊断类型。第一版只覆盖 Eval 已暴露的三类行为异常。"""

    REPEATED_FAILURE = "repeated_failure"    # 同一工具以同一错误类型连续失败
    RECOVERY_SUCCESS = "recovery_success"    # 失败之后重新成功（正向信号）
    POSSIBLE_EARLY_STOP = "possible_early_stop"  # 改过东西却从未验证就收工


class Severity(StrEnum):
    """诊断严重度：info 用于正向信号，其余按影响面递增。"""

    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ObserverDiagnostics(BaseModel):
    """单条诊断载荷：标识 + 严重度 + 该规则的量化指标。

    ``warning`` 沿用需求示例中的字段名，实际承载的是诊断标识（含 recovery_success 这类非告警诊断）。
    """

    warning: DiagnosticKind
    severity: Severity
    metrics: dict[str, Any] = Field(default_factory=dict)


class AgentObserverEvent(BaseModel):
    """agent.observer 事件：把一条行为诊断旁路发布到 EventBus 的信封。"""

    type: Literal["agent.observer"] = "agent.observer"
    run_id: str
    diagnostics: ObserverDiagnostics


@dataclass
class _RunState:
    """单个 run 的行为状态：全部由原始事件增量维护，run 结束后即丢弃。"""

    # 重复失败：以 (tool_name, error_class) 为键，记录本次连续失败涉及的"不同调用"
    fail_key: tuple[str, str] | None = None
    streak_ids: list[str] = field(default_factory=list)
    # 恢复检测：自上次成功以来失败的调用（tool_use_id → tool_name），按调用去重
    pending_failures: dict[str, str] = field(default_factory=dict)
    # 提前结束检测的改动数量仍用于诊断指标；是否缺少验证由 Tracker 统一判断。
    mutating_actions: int = 0
    # 同一 tool_use_id 的重放或内部重试只代表一个观测到的改动调用。
    mutating_action_ids: set[str] = field(default_factory=set)


class Observer:
    """只读行为观测器：把它挂到 EventBus 上即可产出 agent.observer 诊断事件。

    关键约束：
    - 只订阅、只追加事件，不改变任何既有事件的产出、顺序或字段；
    - 自产事件不会被二次观测（observe 只识别具体原始事件类型），因此不存在递归；
    - 按 run_id 隔离状态，子 Agent 的 run 不会污染主 run 的判定。
    """

    def __init__(
        self,
        bus: EventBus,
        *,
        repeat_threshold: int = DEFAULT_REPEAT_THRESHOLD,
        min_mutations: int = 1,
        semantics_tracker: ActionSemanticsTracker | None = None,
        workspace: Path | None = None,
    ) -> None:
        self._bus = bus
        # 阈值至少为 1，避免传入 0 时逐条误报
        self._repeat_threshold = max(1, repeat_threshold)
        self._min_mutations = min_mutations
        self._runs: dict[str, _RunState] = {}
        # 生产 Runner 为每个 run 绑定同一个 Tracker；直接单测 Observer 时则创建本地 Tracker。
        self._default_tracker = semantics_tracker
        self._workspace = workspace
        self._trackers: dict[str, ActionSemanticsTracker] = {}
        self._externally_managed_trackers: set[str] = set()

    # 将 Runner 的实时 Tracker 绑定到对应 run，使 loop 与 Observer 共享同一验证事实源。
    def bind_tracker(self, run_id: str, tracker: ActionSemanticsTracker) -> None:
        """绑定一个 run 级 Tracker；绑定后 Observer 只消费其归一化状态。"""
        self._trackers[run_id] = tracker
        self._externally_managed_trackers.add(run_id)

    # 注册到事件总线：观测事件并旁路发布诊断
    def subscribe(self) -> None:
        """把本观测器注册为事件总线的订阅者。"""
        self._bus.subscribe(self.handle)

    # 观测单条原始事件；产出 0..n 条诊断（不发布，便于单测直接断言）
    def observe(self, event: BaseModel) -> list[AgentObserverEvent]:
        """把一条原始事件喂给各检测器，返回本次命中的诊断列表。"""
        if isinstance(event, RunStartedEvent):
            self._runs[event.run_id] = _RunState()
            if event.run_id not in self._trackers:
                if self._default_tracker is not None:
                    self._trackers[event.run_id] = self._default_tracker
                    self._externally_managed_trackers.add(event.run_id)
                else:
                    self._trackers[event.run_id] = ActionSemanticsTracker(
                        workspace=self._workspace
                    )
            return []
        if isinstance(event, ToolCallStartedEvent):
            self._on_action(event)
            return []
        if isinstance(event, ToolCallFailedEvent):
            return self._on_failure(event)
        if isinstance(event, ToolCallFinishedEvent):
            return self._on_success(event)
        if isinstance(event, RunFinishedEvent):
            return self._on_finish(event)
        # 其余事件（含本层自产的 agent.observer）不产生诊断，因此不存在递归
        return []

    # 作为 EventBus 订阅者：把命中的诊断逐条发布回总线
    async def handle(self, event: BaseModel) -> None:
        """事件总线回调：观测原始事件并旁路发布诊断。"""
        for diagnostic in self.observe(event):
            await self._bus.publish(diagnostic)

    # --- 检测器 -----------------------------------------------------------------

    # 工具开始：本地 Tracker 需要接收原始事件；生产 Tracker 已由 loop 直接更新。
    def _on_action(self, event: ToolCallStartedEvent) -> None:
        state = self._state(event.run_id)
        tracker = self._tracker_for(event.run_id)
        if event.run_id not in self._externally_managed_trackers:
            tracker.on_tool_started(event.tool_name, event.params, event.tool_use_id)
        # 改动数量仍从唯一语义入口派生；验证不在 Observer 重复判定。
        sem = profile_action(event.tool_name, event.params)
        if sem.kind is ActionKind.WRITE:
            self._note_mutating_action(state, event.tool_use_id)

    # 按工具调用身份去重结构化写尝试和已观测 workspace 变化。
    @staticmethod
    def _note_mutating_action(state: _RunState, tool_use_id: str) -> None:
        if tool_use_id in state.mutating_action_ids:
            return
        state.mutating_action_ids.add(tool_use_id)
        state.mutating_actions += 1

    # 重复失败检测：同工具 + 同错误类型 + 连续 >= threshold 次（按调用去重，见下方说明）
    def _on_failure(self, event: ToolCallFailedEvent) -> list[AgentObserverEvent]:
        state = self._state(event.run_id)
        tracker = self._tracker_for(event.run_id)
        if event.run_id not in self._externally_managed_trackers:
            tracker.on_tool_finished(
                event.tool_use_id,
                ok=False,
                error_class=event.error_class,
                workspace_changes=event.workspace_changes,
            )
        if event.workspace_changes:
            self._note_mutating_action(state, event.tool_use_id)
        if is_control_outcome(event.error_class):
            # 控制面拒绝不是执行失败；清掉连续链，但不制造 recovery_success。
            state.fail_key = None
            state.streak_ids = []
            return []
        key = (event.tool_name, event.error_class)
        # 换了工具或换了错误类型，连续失败链即中断，重新计数
        if key != state.fail_key:
            state.fail_key = key
            state.streak_ids = []
        # 同一次工具调用可能因内部重试或事件重放产生多条共享 tool_use_id 的
        # tool.call_failed；这里按调用去重，避免"一次调用多次失败事件"被误判为连续失败多次。
        added = False
        if event.tool_use_id not in state.streak_ids:
            state.streak_ids.append(event.tool_use_id)
            added = True
        state.pending_failures[event.tool_use_id] = event.tool_name

        streak = len(state.streak_ids)
        # 只在"新失败调用"把 streak 推到阈值整数倍的那一刻上报：既保证 >= threshold 必定报警，
        # 又不会对长链失败逐条刷屏，也不会因同一调用的重试事件重复上报（added 守卫）。
        if added and streak >= self._repeat_threshold and streak % self._repeat_threshold == 0:
            severity = (
                Severity.HIGH if streak >= self._repeat_threshold * 2 else Severity.MEDIUM
            )
            return [
                self._emit(
                    event.run_id,
                    DiagnosticKind.REPEATED_FAILURE,
                    severity,
                    {
                        "count": streak,
                        "tool": event.tool_name,
                        "error_class": event.error_class,
                    },
                )
            ]
        return []

    # 恢复检测：失败之后再次出现成功调用，即视为一次恢复
    def _on_success(self, event: ToolCallFinishedEvent) -> list[AgentObserverEvent]:
        state = self._runs.get(event.run_id)
        if state is None:
            return []
        tracker = self._tracker_for(event.run_id)
        if event.run_id not in self._externally_managed_trackers:
            tracker.on_tool_finished(
                event.tool_use_id,
                ok=True,
                error_class=None,
                workspace_changes=event.workspace_changes,
            )
        if event.workspace_changes:
            self._note_mutating_action(state, event.tool_use_id)
        diagnostics: list[AgentObserverEvent] = []
        if state.pending_failures:
            diagnostics.append(
                self._emit(
                    event.run_id,
                    DiagnosticKind.RECOVERY_SUCCESS,
                    Severity.INFO,
                    {
                        "recovery_success": True,
                        "recovery_attempts": len(state.pending_failures),
                        "recovered_by": event.tool_name,
                        "failed_tools": sorted(set(state.pending_failures.values())),
                    },
                )
            )
            state.pending_failures = {}
        # 成功打断"连续失败"链，但不清空 pending_failures 之外的统计
        state.fail_key = None
        state.streak_ids = []
        return diagnostics

    # 提前结束检测：成功结束且 Tracker 仍报告结构化改动未验证。
    def _on_finish(self, event: RunFinishedEvent) -> list[AgentObserverEvent]:
        state = self._runs.pop(event.run_id, None)
        if state is None:
            return []
        tracker = self._tracker_for(event.run_id)
        early_stop = (
            event.status == "success"
            and state.mutating_actions >= self._min_mutations
            and self._tracker_reports_missing_verification(tracker)
        )
        self._trackers.pop(event.run_id, None)
        self._externally_managed_trackers.discard(event.run_id)
        if not early_stop:
            return []
        return [
            self._emit(
                event.run_id,
                DiagnosticKind.POSSIBLE_EARLY_STOP,
                Severity.MEDIUM,
                {
                    "possible_early_stop": True,
                    "missing_verification": True,
                    "steps": event.steps,
                    "mutating_actions": state.mutating_actions,
                },
            )
        ]

    # --- 内部工具 ---------------------------------------------------------------

    # Tracker 是唯一的验证事实源。第二个分支仅兼容缺少 finished 事件的裸 Observer 单测，
    # 让既有“started 即计入诊断指标”的事件流仍可被诊断；真实 Runner 总会走第一个分支。
    @staticmethod
    def _tracker_reports_missing_verification(tracker: ActionSemanticsTracker) -> bool:
        if tracker.mutated_without_verify():
            return True
        snapshot = tracker.snapshot()
        return (
            snapshot.structured_mutation_attempts > 0
            and snapshot.structured_mutations == 0
            and snapshot.verification_events == 0
        )

    # 取出（必要时创建）某个 run 的 Tracker；无 Runner 绑定时用于直接喂事件的单测。
    def _tracker_for(self, run_id: str) -> ActionSemanticsTracker:
        tracker = self._trackers.get(run_id)
        if tracker is None:
            tracker = ActionSemanticsTracker(workspace=self._workspace)
            self._trackers[run_id] = tracker
        return tracker

    # 取出（必要时创建）某个 run 的状态：容忍没有 run.started 的裸事件流（如单测直接喂事件）
    def _state(self, run_id: str) -> _RunState:
        state = self._runs.get(run_id)
        if state is None:
            state = _RunState()
            self._runs[run_id] = state
        return state

    # 构造一条诊断事件（计数器曾计划服务 failure_repeat_rate 指标，指标未落地即删）
    def _emit(
        self,
        run_id: str,
        kind: DiagnosticKind,
        severity: Severity,
        metrics: dict[str, Any],
    ) -> AgentObserverEvent:
        return AgentObserverEvent(
            run_id=run_id,
            diagnostics=ObserverDiagnostics(warning=kind, severity=severity, metrics=metrics),
        )


__all__ = [
    "DEFAULT_REPEAT_THRESHOLD",
    "AgentObserverEvent",
    "DiagnosticKind",
    "Observer",
    "ObserverDiagnostics",
    "Severity",
    "is_structured_mutation",
]
