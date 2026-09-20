"""
Agent 活动状态层（Agent Activity State Layer）。

职责：把底层 tool/step 原始事件翻译成稳定的、与模型无关的 Agent 活动状态，供各客户端统一展示。
架构位置：位于可观测性基础设施层，作为 EventBus 的旁路订阅者，不参与 Agent 执行决策。
主要流程：订阅原始事件 → 按确定性规则映射为 AgentActivity → 旁路发布 agent.activity 事件（仅追加）。

设计边界（本层刻意不做的三件事）：
1. 不读取 reasoning_content / thinking tokens——不同模型支持程度不同，活动状态必须与模型解耦；
2. 不展示模型内部思维过程（CoT），只展示 Agent 所处阶段；
3. 不改变任何既有事件的产出与顺序——翻译结果以新增事件的形式旁路发布。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from kama_claude.core.actions.semantics import ActionKind, ActionSemantics, profile_action
from kama_claude.core.bus.events import (
    RunFinishedEvent,
    RunStartedEvent,
    StepStartedEvent,
    ToolCallFailedEvent,
    ToolCallStartedEvent,
)
from kama_claude.core.events.bus import EventBus


# 生成当前 UTC 时间的 ISO8601 字符串
def _now() -> str:
    return datetime.now(UTC).isoformat()


class ActivityKind(StrEnum):
    """Agent 活动状态类型。第一版只支持以下五种，覆盖一次 run 的主要阶段。"""

    PLANNING = "planning"      # 正在分析任务
    EXPLORING = "exploring"    # 正在读取项目文件
    EXECUTING = "executing"    # 正在修改文件
    VERIFYING = "verifying"    # 正在运行测试
    RECOVERING = "recovering"  # 检测到失败，正在调整


class ActivityStatus(StrEnum):
    """活动状态的生命周期标记：active=该状态正在进行，idle=本轮 run 已结束。"""

    ACTIVE = "active"
    IDLE = "idle"


# 每种活动状态对应的稳定中文描述；不随模型、工具或参数变化，保证 UI 文案可预期
ACTIVITY_MESSAGES: dict[ActivityKind, str] = {
    ActivityKind.PLANNING: "正在分析任务",
    ActivityKind.EXPLORING: "正在读取项目文件",
    ActivityKind.EXECUTING: "正在修改文件",
    ActivityKind.VERIFYING: "正在运行测试",
    ActivityKind.RECOVERING: "检测到失败，正在调整",
}

# 工具语义表（只读 / 规划 / bash 验证关键词）已统一迁至 core/actions/semantics.py 与
# core/actions/shell.py；本层改为从 profile_action 的语义画像**派生**活动阶段，
# 不再维护独立分类表（Phase 3：消灭重复分类表）。


class AgentActivity(BaseModel):
    """一次 Agent 活动状态：由原始事件翻译得到的稳定状态对象。

    字段语义刻意分工：
    - ``type``/``message`` 描述阶段本身（稳定、可预期，不随模型变化）；
    - ``related_tool`` 承载触发该状态的工具名（易变、细节）；
    - ``status`` 区分进行中与已结束，便于 UI 清空指示器。
    """

    type: ActivityKind
    message: str
    status: ActivityStatus = ActivityStatus.ACTIVE
    related_tool: str | None = None
    timestamp: str

    # 判断两个活动状态是否描述同一件事（用于去重/回归断言）
    def is_same_state(self, other: AgentActivity) -> bool:
        """比较两条活动的阶段、状态与关联工具是否一致。"""
        return (
            self.type == other.type
            and self.status == other.status
            and self.related_tool == other.related_tool
        )


class AgentActivityEvent(BaseModel):
    """agent.activity 事件：把活动状态旁路发布到 EventBus 的信封。

    不含 ``ts`` 字段——时间戳由 ``activity.timestamp`` 承载，避免双重时间源。
    """

    type: Literal["agent.activity"] = "agent.activity"
    run_id: str
    activity: AgentActivity


# 由语义画像派生活动阶段；Bash 的 presentation 在 classify_tool 中按工具身份固定处理。
def _activity_kind_from(sem: ActionSemantics) -> ActivityKind:
    if sem.is_verification:
        return ActivityKind.VERIFYING
    if sem.kind is ActionKind.PLAN:
        return ActivityKind.PLANNING
    if sem.kind is ActionKind.READ:
        return ActivityKind.EXPLORING
    return ActivityKind.EXECUTING


# 公开为 classify_tool：非 Bash 工具沿用 ActionSemantics，Bash presentation 不解析 command 文本。
def classify_tool(tool_name: str, params: Mapping[str, object]) -> ActivityKind:
    if tool_name == "bash":
        return ActivityKind.EXECUTING
    return _activity_kind_from(profile_action(tool_name, params))


# 用固定的状态文案构造一条 active 活动状态
def _make_activity(kind: ActivityKind, related_tool: str | None = None) -> AgentActivity:
    return AgentActivity(
        type=kind,
        # Bash 与结构化写工具同属 executing 阶段，但展示为执行命令，避免误导为文件修改。
        message=(
            "正在执行命令"
            if related_tool == "bash"
            else "正在更新计划"
            if related_tool in {"task_plan", "task_update"}
            else ACTIVITY_MESSAGES[kind]
        ),
        status=ActivityStatus.ACTIVE,
        related_tool=related_tool,
        timestamp=_now(),
    )


# 纯映射函数：把一条原始事件翻译为活动状态，无 UI 含义的事件返回 None
def map_event_to_activity(event: BaseModel) -> AgentActivity | None:
    """raw event → AgentActivity 的确定性映射，不持有任何状态，便于单测直接覆盖。

    映射规则（第一版）：
    - run.started / step.started           → planning（模型正在决策下一步）
    - tool.call_started(read_file...)      → exploring
    - tool.call_started(bash, 测试命令)    → verifying
    - tool.call_started(task_*, spawn_*)   → planning
    - tool.call_started(其余/未知工具)      → executing
    - tool.call_failed                     → recovering
    - 其余事件（llm.*、tool.call_finished、permission.* 等）→ None（不产生活动状态）
    """
    if isinstance(event, RunStartedEvent | StepStartedEvent):
        return _make_activity(ActivityKind.PLANNING)
    if isinstance(event, ToolCallStartedEvent):
        kind = classify_tool(event.tool_name, event.params)
        return _make_activity(kind, related_tool=event.tool_name)
    if isinstance(event, ToolCallFailedEvent):
        return _make_activity(ActivityKind.RECOVERING, related_tool=event.tool_name)
    return None


class ActivityTranslator:
    """把 EventBus 上的原始事件旁路翻译为 agent.activity 事件。

    关键约束：
    - 只订阅、只追加事件：不改变任何既有事件的产出、顺序或字段，也不参与 Agent 决策；
    - 自产事件不会被二次翻译（映射函数对 agent.activity 返回 None），因此不存在递归；
    - 为每个 run 记录最近一次活动阶段，使 run.finished 能补发一条 idle 终态供 UI 清空指示器。
    """

    def __init__(self, bus: EventBus) -> None:
        self._bus = bus
        self._last_kind: dict[str, ActivityKind] = {}

    # 注册到事件总线：翻译并发布 agent.activity（作为旁路，不阻塞也不影响原事件流）
    def subscribe(self) -> None:
        """把本翻译器注册为事件总线的订阅者。"""
        self._bus.subscribe(self.handle)

    # 翻译单条原始事件；无对应活动状态时返回 None（不发布，便于单测直接断言）
    def translate(self, event: BaseModel) -> AgentActivityEvent | None:
        """把一条原始事件翻译为 agent.activity 事件，无 UI 含义的事件返回 None。"""
        if isinstance(event, RunFinishedEvent):
            return self._finalize(event)
        activity = map_event_to_activity(event)
        run_id = getattr(event, "run_id", None)
        if activity is None or not isinstance(run_id, str):
            return None
        self._last_kind[run_id] = activity.type
        return AgentActivityEvent(run_id=run_id, activity=activity)

    # 作为 EventBus 订阅者：翻译成功后把 agent.activity 发布回总线
    async def handle(self, event: BaseModel) -> None:
        """事件总线回调：翻译原始事件并旁路发布活动状态。"""
        translated = self.translate(event)
        if translated is not None:
            await self._bus.publish(translated)

    # run 结束时补发 idle 终态，携带该 run 最近一次的活动阶段
    def _finalize(self, event: RunFinishedEvent) -> AgentActivityEvent:
        kind = self._last_kind.pop(event.run_id, ActivityKind.PLANNING)
        message = "任务已完成" if event.status == "success" else "任务已结束"
        return AgentActivityEvent(
            run_id=event.run_id,
            activity=AgentActivity(
                type=kind,
                message=message,
                status=ActivityStatus.IDLE,
                related_tool=None,
                timestamp=_now(),
            ),
        )


__all__ = [
    "ACTIVITY_MESSAGES",
    "ActivityKind",
    "ActivityStatus",
    "ActivityTranslator",
    "AgentActivity",
    "AgentActivityEvent",
    "classify_tool",
    "map_event_to_activity",
]
