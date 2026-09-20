"""
Agent 活动状态层单元测试。

职责：验证 raw event → AgentActivity 映射的确定性、旁路发布的隔离性，以及挂载翻译器后 Agent 行为不变。
架构位置：位于测试层，不参与生产运行；用于约束 activity 模块的公开行为和回归边界。
主要流程：直接调用纯映射函数做表驱动断言，再通过真实 EventBus 验证事件产出与旁路隔离，最后跑一次真实 AgentLoop 做回归。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from kama_claude.core.bus.events import (
    LlmTokenEvent,
    PermissionRequestedEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StepFinishedEvent,
    StepStartedEvent,
    ToolCallFailedEvent,
    ToolCallFinishedEvent,
    ToolCallStartedEvent,
)
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.activity import (
    ACTIVITY_MESSAGES,
    ActivityKind,
    ActivityStatus,
    ActivityTranslator,
    AgentActivity,
    AgentActivityEvent,
    map_event_to_activity,
)
from kama_claude.core.events.bus import EventBus
from kama_claude.core.events.writer import EventWriter
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import AgentLoop
from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.registry import ToolRegistry

# --- helpers -----------------------------------------------------------------


def _tool_started(tool_name: str, params: dict[str, object] | None = None) -> ToolCallStartedEvent:
    """构造一条 tool.call_started 原始事件。"""
    return ToolCallStartedEvent(
        run_id="r1", tool_use_id="t1", tool_name=tool_name, params=params or {}, ts="t"
    )


def _collect(bus: EventBus) -> list[BaseModel]:
    """订阅 bus 并把收到的每个事件追加到列表，用于断言事件产出。"""
    collected: list[BaseModel] = []

    async def _h(e: BaseModel) -> None:
        collected.append(e)

    bus.subscribe(_h)
    return collected


def _types(events: list[BaseModel]) -> list[str]:
    """取出事件列表的 type 序列，便于整体比对。"""
    return [str(getattr(e, "type", "")) for e in events]


def _activities(events: list[BaseModel]) -> list[AgentActivity]:
    """从事件列表中挑出 agent.activity 并展开其活动状态。"""
    return [e.activity for e in events if isinstance(e, AgentActivityEvent)]  # type: ignore[attr-defined]


def _types_from_file(lines: list[dict[str, object]]) -> list[str]:
    """从 events.jsonl 解析出的字典列表中取出 type 序列。"""
    return [str(entry.get("type", "")) for entry in lines]


def _two_step_echo_provider() -> tuple[_MockProvider, ToolRegistry]:
    """构造"调用一次 echo 工具 → 收尾"的预置 provider 与工具注册表。"""
    registry = ToolRegistry()
    registry.register(_EchoTool())
    provider = _MockProvider(
        [
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[ToolCallBlock(id="t1", name="echo", input={"msg": "hi"})],
            ),
            LlmResponse(stop_reason="end_turn", text="done"),
        ]
    )
    return provider, registry


# --- 映射表：raw event → AgentActivity ---------------------------------------


# 功能：验证需求给出的基准样例——read_file 被翻译为 exploring 状态且携带工具名
# 设计：直接断言 type/message/status/related_tool 四个字段而非只断言 type，确保"稳定状态 + 工具细节"的字段分工没有被写反
def test_read_file_maps_to_exploring() -> None:
    activity = map_event_to_activity(_tool_started("read_file", {"path": "a.py"}))
    assert activity is not None
    assert activity.type == ActivityKind.EXPLORING
    assert activity.message == ACTIVITY_MESSAGES[ActivityKind.EXPLORING]
    assert activity.status == ActivityStatus.ACTIVE
    assert activity.related_tool == "read_file"
    # 时间戳必须可被消费方解析，避免 UI 侧拿到非法时间
    assert datetime.fromisoformat(activity.timestamp) is not None


# 功能：验证 Bash 无论命令内容都使用执行命令的 presentation 文案
# 设计：使用测试命令覆盖旧的文本分流路径，证明 Activity 不再解析 Bash 内容且不误报文件修改
def test_bash_test_command_maps_to_command_presentation() -> None:
    activity = map_event_to_activity(_tool_started("bash", {"command": "pytest -q tests"}))
    assert activity is not None
    assert activity.type == ActivityKind.EXECUTING
    assert activity.message == "正在执行命令"
    assert activity.related_tool == "bash"


# 功能：验证 bash 的非测试命令（如 ls）仍判为 executing，不会被误报成"正在运行测试"
# 设计：与上一条用例成对，锚定关键词分支的负向边界，防止关键词表被放宽后出现假阳性
def test_bash_plain_command_maps_to_executing() -> None:
    activity = map_event_to_activity(_tool_started("bash", {"command": "ls -la"}))
    assert activity is not None
    assert activity.type == ActivityKind.EXECUTING
    assert activity.message == "正在执行命令"


# 功能：验证 bash 缺少 command 参数时按 executing 兜底而不抛异常
# 设计：模型产出的参数可能不完整，这里断言降级路径，避免活动层成为新的崩溃点
def test_bash_without_command_maps_to_executing() -> None:
    activity = map_event_to_activity(_tool_started("bash", {}))
    assert activity is not None
    assert activity.type == ActivityKind.EXECUTING


# 功能：验证写文件与未知工具分别映射为 executing
# 设计：把"写入类"与"未知工具兜底"合并断言，确认兜底策略是 executing 而非 exploring，避免把未知动作误报为只读
def test_write_and_unknown_tools_map_to_executing() -> None:
    for tool_name in ("write_file", "some_future_tool"):
        activity = map_event_to_activity(_tool_started(tool_name))
        assert activity is not None
        assert activity.type == ActivityKind.EXECUTING
        assert activity.related_tool == tool_name


# 功能：验证工具身份到 Activity 文案的完整 Phase 2C 映射。
# 设计：表驱动覆盖读、写、Bash、计划和未知工具，避免只验证 Bash 而遗漏既有文案。
def test_activity_messages_follow_tool_identity() -> None:
    cases = [
        ("read_file", {}, "正在读取项目文件"),
        ("list_dir", {}, "正在读取项目文件"),
        ("write_file", {}, "正在修改文件"),
        ("edit", {}, "正在修改文件"),
        ("bash", {"command": "pwd && ls -la"}, "正在执行命令"),
        ("bash", {"command": "python -m unittest discover"}, "正在执行命令"),
        ("task_plan", {}, "正在更新计划"),
        ("task_update", {}, "正在更新计划"),
        ("unknown_tool", {}, "正在修改文件"),
    ]
    for tool_name, params, expected_message in cases:
        activity = map_event_to_activity(_tool_started(tool_name, params))
        assert activity is not None
        assert activity.message == expected_message, tool_name


# 功能：验证规划类工具（task_* / spawn_agent）映射为 planning
# 设计：遍历整张工具语义表的规划分支，确保新增规划工具时映射表被一并维护
def test_planning_tools_map_to_planning() -> None:
    for tool_name in ("task_plan", "task_update", "task_list", "task_get", "spawn_agent"):
        activity = map_event_to_activity(_tool_started(tool_name))
        assert activity is not None
        assert activity.type == ActivityKind.PLANNING


# 功能：验证只读类工具（read_file/list_dir/glob/grep）统一映射为 exploring
# 设计：与 planning 表对称，锁定只读工具集合，防止某类检索工具被漏配后落到 executing 兜底
def test_read_only_tools_map_to_exploring() -> None:
    for tool_name in ("read_file", "list_dir", "glob", "grep"):
        activity = map_event_to_activity(_tool_started(tool_name))
        assert activity is not None
        assert activity.type == ActivityKind.EXPLORING


# 功能：验证 run.started 与 step.started 均映射为 planning（模型正在决策下一步）
# 设计：两个入口事件共用一个断言，确认"每步开始"和"整轮开始"对外呈现一致，UI 无需区分二者
def test_run_and_step_started_map_to_planning() -> None:
    for event in (
        RunStartedEvent(run_id="r1", goal="g", ts="t"),
        StepStartedEvent(run_id="r1", step=1, ts="t"),
    ):
        activity = map_event_to_activity(event)
        assert activity is not None
        assert activity.type == ActivityKind.PLANNING
        # 阶段级事件没有"触发工具"，related_tool 必须为空，避免 UI 展示不存在的工具
        assert activity.related_tool is None


# 功能：验证 tool.call_failed 映射为 recovering 且保留失败工具名
# 设计：失败是 Agent 自我调整的信号，断言 recovering + related_tool，确认 UI 能显示"哪一步在重试"
def test_tool_failed_maps_to_recovering() -> None:
    activity = map_event_to_activity(
        ToolCallFailedEvent(
            run_id="r1",
            tool_use_id="t1",
            tool_name="bash",
            error_class="runtime_error",
            error_message="boom",
            elapsed_ms=1,
            ts="t",
        )
    )
    assert activity is not None
    assert activity.type == ActivityKind.RECOVERING
    assert activity.related_tool == "bash"


# 功能：验证无 UI 含义的事件（tool 完成、llm.token、step 完成、permission）不产生活动状态
# 设计：逐个断言返回 None，锁定映射函数的"白名单"语义——新事件默认不产生 noise，只有显式登记才翻译
def test_events_without_ui_meaning_return_none() -> None:
    events: list[BaseModel] = [
        ToolCallFinishedEvent(
            run_id="r1", tool_use_id="t1", tool_name="read_file", elapsed_ms=1, ts="t"
        ),
        StepFinishedEvent(run_id="r1", step=1, ts="t"),
        LlmTokenEvent(run_id="r1", token="hi", ts="t"),
        PermissionRequestedEvent(
            run_id="r1",
            tool_use_id="t1",
            tool_name="bash",
            params={},
            param_preview="p",
            session_id="s1",
            ts="t",
        ),
        AgentActivityEvent(
            run_id="r1",
            activity=AgentActivity(
                type=ActivityKind.EXPLORING, message="m", timestamp="t"
            ),
        ),
    ]
    for event in events:
        assert map_event_to_activity(event) is None


# 功能：验证活动状态只暴露规定的五个字段，不含 reasoning/thinking 等模型内部字段
# 设计：断言 model_fields 的精确集合，把"不读取思维链"这条设计约束固化成可执行契约，防止后续被顺手加上
def test_activity_model_has_exactly_stipulated_fields() -> None:
    assert set(AgentActivity.model_fields) == {
        "type",
        "message",
        "status",
        "related_tool",
        "timestamp",
    }


# 功能：验证第一版恰好只支持 planning/exploring/executing/verifying/recovering 五种状态
# 设计：锁定枚举取值集合，防止本阶段悄悄引入未被需求授权的状态类型导致客户端契约漂移
def test_activity_kinds_match_first_version_scope() -> None:
    assert {k.value for k in ActivityKind} == {
        "planning",
        "exploring",
        "executing",
        "verifying",
        "recovering",
    }
    assert set(ACTIVITY_MESSAGES) == set(ActivityKind)


# 功能：验证 is_same_state 只比较阶段/状态/工具，忽略时间戳
# 设计：时间戳天然不同，若参与比较会让"同一状态"判断永远为假；用两个不同时间的同态活动断言等方法可用
def test_is_same_state_ignores_timestamp() -> None:
    a = AgentActivity(type=ActivityKind.EXPLORING, message="m", timestamp="t1")
    b = AgentActivity(type=ActivityKind.EXPLORING, message="m", timestamp="t2")
    c = AgentActivity(type=ActivityKind.EXECUTING, message="m", timestamp="t2")
    assert a.is_same_state(b)
    assert not a.is_same_state(c)


# --- 旁路发布：ActivityTranslator -------------------------------------------


# 功能：验证翻译器挂在总线上后，原始事件之外会多出一条 agent.activity 事件
# 设计：订阅收集器后发布一条 tool.call_started，断言事件序列为 [原始, 活动]，确认"只追加"的顺序语义
async def test_translator_appends_agent_activity_event() -> None:
    bus = EventBus()
    collected = _collect(bus)
    ActivityTranslator(bus).subscribe()

    await bus.publish(_tool_started("read_file"))

    assert _types(collected) == ["tool.call_started", "agent.activity"]
    activity_events = [e for e in collected if isinstance(e, AgentActivityEvent)]
    assert activity_events[0].run_id == "r1"
    assert activity_events[0].activity.type == ActivityKind.EXPLORING


# 功能：验证翻译器不会翻译自己的产物，因此不存在无限递归
# 设计：直接向挂了翻译器的总线发布 agent.activity，断言只收到这一条；若缺少类型守卫，此用例会因递归爆栈而失败
async def test_translator_does_not_translate_its_own_event() -> None:
    bus = EventBus()
    collected = _collect(bus)
    ActivityTranslator(bus).subscribe()

    await bus.publish(
        AgentActivityEvent(
            run_id="r1",
            activity=AgentActivity(type=ActivityKind.PLANNING, message="m", timestamp="t"),
        )
    )

    assert _types(collected) == ["agent.activity"]


# 功能：验证 run.finished 时补发一条 idle 终态活动，并携带该 run 最近一次的阶段
# 设计：先探索后结束，断言 type 保留 exploring 且 status 翻为 idle，确认 UI 既能识别"哪个阶段结束"也能据此清空指示器
async def test_run_finished_emits_idle_terminal_activity() -> None:
    bus = EventBus()
    collected = _collect(bus)
    ActivityTranslator(bus).subscribe()

    await bus.publish(_tool_started("read_file"))
    await bus.publish(RunFinishedEvent(run_id="r1", status="success", steps=1, ts="t"))

    last = _activities(collected)[-1]
    assert last.type == ActivityKind.EXPLORING
    assert last.status == ActivityStatus.IDLE
    assert last.related_tool is None
    assert last.message == "任务已完成"


# 功能：验证失败的 run 结束时终态文案区分失败，且未产生过活动的 run 也有默认终态
# 设计：覆盖"失败"与"空 run"两条边界，确认 _finalize 取值不依赖是否曾有过活动，避免 KeyError 类崩溃
async def test_run_finished_handles_failed_and_empty_runs() -> None:
    bus = EventBus()
    collected = _collect(bus)
    ActivityTranslator(bus).subscribe()

    await bus.publish(_tool_started("write_file"))
    await bus.publish(RunFinishedEvent(run_id="r1", status="failed", steps=1, ts="t"))
    await bus.publish(RunFinishedEvent(run_id="r2", status="failed", steps=0, ts="t"))

    acts = _activities(collected)
    assert acts[0].type == ActivityKind.EXECUTING
    assert acts[0].status == ActivityStatus.ACTIVE
    # r1 曾有活动：终态沿用最近阶段并翻为 idle，文案走失败分支
    assert acts[1].type == ActivityKind.EXECUTING
    assert acts[1].status == ActivityStatus.IDLE
    assert acts[1].message == "任务已结束"
    # r2 从未产生过活动：仍能给出默认终态，不应抛 KeyError
    assert acts[2].type == ActivityKind.PLANNING
    assert acts[2].status == ActivityStatus.IDLE


# 功能：回归验证——挂载翻译器不改变既有事件流的内容与顺序（旁路隔离）
# 设计：同一条事件序列分别灌入"无翻译器"与"有翻译器"两条总线，过滤掉新增的活动事件后逐项比对，证明零侵入
async def test_translator_does_not_alter_existing_event_stream() -> None:
    events: list[BaseModel] = [
        RunStartedEvent(run_id="r1", goal="g", ts="t"),
        StepStartedEvent(run_id="r1", step=1, ts="t"),
        _tool_started("read_file"),
        ToolCallFinishedEvent(
            run_id="r1", tool_use_id="t1", tool_name="read_file", elapsed_ms=1, ts="t"
        ),
        StepFinishedEvent(run_id="r1", step=1, ts="t"),
        RunFinishedEvent(run_id="r1", status="success", steps=1, ts="t"),
    ]

    plain_bus = EventBus()
    plain = _collect(plain_bus)
    for event in events:
        await plain_bus.publish(event)

    wired_bus = EventBus()
    wired = _collect(wired_bus)
    ActivityTranslator(wired_bus).subscribe()
    for event in events:
        await wired_bus.publish(event)

    raw_only = [t for t in _types(wired) if t != "agent.activity"]
    assert raw_only == _types(plain)
    # 6 条原始事件中只有 4 条有 UI 含义（tool.call_finished 与 step.finished 不产生活动），故新增 4 条活动事件
    assert _types(wired).count("agent.activity") == 4


# --- 回归：AgentLoop 行为与工具调用次数不变 ----------------------------------

_ECHO_CALLS: list[str] = []


class _EchoTool(BaseTool):
    """记录被调用次数并回显输入，用于验证工具调用次数不变。"""

    name = "echo"
    description = "Echoes msg"
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {"msg": {"type": "string"}},
        "required": ["msg"],
    }

    async def invoke(self, params: dict[str, object]) -> ToolResult:
        """记录一次调用并返回回显结果。"""
        _ECHO_CALLS.append(str(params["msg"]))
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


# 功能：回归验证——在活动层挂载的情况下，AgentLoop 的终态、步数与工具调用次数与改造前完全一致
# 设计：用真实 AgentLoop + 真实注册表跑"调工具→收尾"两步路径，同时断言工具恰好被调用一次且确实产出了活动事件，
#       一次性覆盖需求要求的三项回归（行为不变 / 调用次数不变 / 活动层生效）
async def test_loop_behaviour_unchanged_with_activity_layer() -> None:
    _ECHO_CALLS.clear()
    bus = EventBus()
    collected = _collect(bus)
    ActivityTranslator(bus).subscribe()

    provider, registry = _two_step_echo_provider()
    loop = AgentLoop(provider, registry, bus)  # type: ignore[arg-type]
    ctx = ExecutionContext(run_id="r1", goal="g", max_steps=5)

    await loop.run(ctx)

    assert ctx.status == "success"
    assert ctx.step == 2
    assert _ECHO_CALLS == ["hi"]
    assert _activities(collected)


# --- 回归：活动事件确实落盘（可回放），且未接线时零产出 ---------------------


# 功能：验证真实 AgentLoop 跑完后 agent.activity 会经 EventWriter 落进 events.jsonl（回放数据源）
# 设计：用真实 EventWriter + 真实 AgentLoop 搭出与 daemon 同构的写入链并直接检查落盘文件，
#       证明新事件不只是内存广播，也能被持久化与回放——这是 UI 重连后仍能还原阶段的前提
async def test_activity_events_persisted_to_events_jsonl(tmp_path: Path) -> None:
    bus = EventBus()
    ActivityTranslator(bus).subscribe()
    provider, registry = _two_step_echo_provider()
    events_path = tmp_path / "events.jsonl"

    async with EventWriter(events_path) as writer:
        writer.subscribe(bus)
        loop = AgentLoop(provider, registry, bus)  # type: ignore[arg-type]
        await loop.run(ExecutionContext(run_id="r1", goal="g", max_steps=5))

    lines = [
        json.loads(line)
        for line in events_path.read_text(encoding="utf-8").splitlines()
        if line
    ]
    activities = [e for e in lines if e["type"] == "agent.activity"]
    assert activities
    assert activities[0]["run_id"] == "r1"
    # 工具级事件被翻译为 executing 并带上工具名
    tool_activities = [e["activity"] for e in activities if e["activity"]["related_tool"] == "echo"]
    assert tool_activities
    assert tool_activities[0]["type"] == ActivityKind.EXECUTING
    # 阶段级事件（step.started）也被覆盖为 planning，两类事件都不遗漏
    assert {e["activity"]["type"] for e in activities} == {"planning", "executing"}
    # 原始事件必须一条不少地照旧落盘，证明旁路只做追加
    raw_types = _types_from_file(lines)
    assert "tool.call_started" in raw_types
    assert "tool.call_finished" in raw_types
    assert "agent.activity" in raw_types
    # 事件序列中原始事件与活动事件交替出现，但原始事件的相对顺序未被破坏
    assert [t for t in raw_types if t != "agent.activity"] == [
        "step.started",
        "tool.call_started",
        "tool.call_finished",
        "step.finished",
        "step.started",
        "step.finished",
    ]


# 功能：验证未接线活动层时事件日志里没有任何 agent.activity（对照实验）
# 设计：与上一条用例同构但跳过 subscribe，断言产出为 0——这正是 KamaEval 等直接使用 AgentRunner
#       的路径不受本改造影响的依据，把"Eval case 不受影响"从口头承诺变成可执行断言
async def test_no_activity_events_without_translator(tmp_path: Path) -> None:
    bus = EventBus()
    provider, registry = _two_step_echo_provider()
    events_path = tmp_path / "events.jsonl"

    async with EventWriter(events_path) as writer:
        writer.subscribe(bus)
        loop = AgentLoop(provider, registry, bus)  # type: ignore[arg-type]
        await loop.run(ExecutionContext(run_id="r1", goal="g", max_steps=5))

    lines = [json.loads(line) for line in events_path.read_text().splitlines() if line]
    assert [e for e in lines if e["type"] == "agent.activity"] == []
    assert "tool.call_started" in _types_from_file(lines)
