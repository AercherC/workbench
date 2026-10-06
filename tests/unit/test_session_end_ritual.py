"""
会话结束仪式（D2 session_end_ritual）单元测试。

职责：约束仪式提醒的触发口径——end_turn 且 run 内有结构化改动、同一 run 一次、
与 A2 在同一 end_turn 分支接力而非叠加、剩余步数护栏、无 tracker（子代理）失活。
架构位置：位于测试层，mock LLM 驱动真实 AgentLoop，不依赖网络与真实工具。
主要流程：预设响应序列驱动 loop → 断言提醒注入次数、步数与消息角色交替。
"""

from __future__ import annotations

import pytest

from kama_claude.core.actions.tracker import ActionSemanticsTracker
from kama_claude.core.config import KamaConfig, _apply_env, _apply_toml
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import (
    _END_VERIFY_REMINDER,
    _SESSION_END_RITUAL,
    _VERIFIED_CHANGES_CLOSEOUT,
    AgentLoop,
)
from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.registry import ToolRegistry

# --- stubs（与 test_loop_act_verify 同款最小桩） -------------------------------


class _MockProvider:
    """按序返回预设响应；与生产 chat 签名一致，隔离网络。"""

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


class _ProbeTool(BaseTool):
    """语义真名工具桩：profile_action 按工具名推导语义，write_file 即结构化写。"""

    description = "probe tool stub"
    input_schema: dict[str, object] = {"type": "object", "properties": {}, "required": []}

    def __init__(self, name: str) -> None:
        self.name = name

    async def invoke(self, params: dict[str, object]) -> ToolResult:
        return ToolResult(content="ok")


def _tc(name: str, uid: str, inp: dict[str, object] | None = None) -> ToolCallBlock:
    return ToolCallBlock(id=uid, name=name, input=inp or {})


def _probe_registry() -> ToolRegistry:
    registry = ToolRegistry()
    for name in ("read_file", "bash", "write_file"):
        registry.register(_ProbeTool(name))
    return registry


def _ctx(max_steps: int = 5) -> ExecutionContext:
    return ExecutionContext(run_id="r1", goal="test goal", max_steps=max_steps)


def _make_loop(
    provider: _MockProvider,
    *,
    session_end_ritual: bool = True,
    verify_before_end: bool = False,
    tracker: ActionSemanticsTracker | None = None,
    max_steps: int = 5,
) -> AgentLoop:
    return AgentLoop(
        provider, _probe_registry(), EventBus(),
        verify_before_end=verify_before_end,
        session_end_ritual=session_end_ritual,
        semantics_tracker=tracker,
    )


# 汇总消息历史里所有 <system-reminder> 文本块内容
def _reminder_texts(ctx: ExecutionContext) -> list[str]:
    texts: list[str] = []
    for m in ctx.messages:
        content = m.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if (
                isinstance(block, dict)
                and block.get("type") == "text"
                and "<system-reminder>" in str(block.get("text", ""))
            ):
                texts.append(str(block["text"]))
    return texts


# --- 仪式触发口径 ---------------------------------------------------------------


# 功能：仪式开启时，dirty run 的首次 end_turn 被拦下注入交接提醒并多走一步，第二次放行
# 设计：隔离 A2（verify_before_end=False），写一步 + 两次 end_turn；断言 success、
#       步数 3、仪式提醒恰好一条、消息角色严格交替——单次语义与协议合法性联合护栏
async def test_ritual_fires_once_then_passes() -> None:
    tracker = ActionSemanticsTracker()
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="done"),
        LlmResponse(stop_reason="end_turn", text="done for real"),
    ])
    loop = _make_loop(provider, tracker=tracker)
    ctx = _ctx()
    await loop.run(ctx)

    assert ctx.status == "success"
    assert ctx.step == 3
    assert sum(1 for t in _reminder_texts(ctx) if t == _SESSION_END_RITUAL) == 1
    roles = [m["role"] for m in ctx.messages]
    assert roles == ["user", "assistant", "user", "assistant", "user", "assistant"]


# 功能：A2 与仪式接力而非叠加——首个 end_turn 注入 A2，下一个 end_turn 才注入仪式
# 设计：两开关同开（默认形态），写后未验证连续三次 end_turn；断言两种提醒各恰好一条、
#       最终 success——交接一步、验证一步各自专注，不把双提醒堆进同一步
async def test_ritual_relays_after_a2() -> None:
    tracker = ActionSemanticsTracker()
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="v1"),
        LlmResponse(stop_reason="end_turn", text="v2"),
        LlmResponse(stop_reason="end_turn", text="v3"),
    ])
    loop = _make_loop(
        provider, tracker=tracker, verify_before_end=True,
    )
    ctx = _ctx()
    await loop.run(ctx)

    assert ctx.status == "success"
    assert ctx.step == 4
    assert sum(1 for t in _reminder_texts(ctx) if t == _SESSION_END_RITUAL) == 1
    assert sum(1 for t in _reminder_texts(ctx) if t == _END_VERIFY_REMINDER) == 1


# 功能：验证 A2、验证后收尾和 D2 在同一 run 中按顺序接力且状态不跨 run 共享
# 设计：同一五步脚本用两个全新 loop/tracker/provider/context 重放，筛选三种目标提醒断言顺序、次数、终态与消息协议
async def test_completion_reminders_relay_and_reset_per_run() -> None:
    contexts: list[ExecutionContext] = []
    for index in range(2):
        provider = _MockProvider([
            LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
            LlmResponse(stop_reason="end_turn", text="a2"),
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[_tc("bash", "t3", {"command": "pytest -q"})],
            ),
            LlmResponse(stop_reason="end_turn", text="d2"),
            LlmResponse(stop_reason="end_turn", text="final answer"),
        ])
        tracker = ActionSemanticsTracker()
        loop = _make_loop(
            provider,
            tracker=tracker,
            verify_before_end=True,
            session_end_ritual=True,
        )
        ctx = ExecutionContext(
            run_id=f"completion-reminders-{index}",
            goal="test goal",
            max_steps=7,
        )
        await loop.run(ctx)
        contexts.append(ctx)

    expected_reminders = [
        _END_VERIFY_REMINDER,
        _VERIFIED_CHANGES_CLOSEOUT,
        _SESSION_END_RITUAL,
    ]
    for ctx in contexts:
        reminders = [
            text
            for text in _reminder_texts(ctx)
            if text in {
                _END_VERIFY_REMINDER,
                _VERIFIED_CHANGES_CLOSEOUT,
                _SESSION_END_RITUAL,
            }
        ]
        assert reminders == expected_reminders
        assert reminders.count(_END_VERIFY_REMINDER) == 1
        assert reminders.count(_VERIFIED_CHANGES_CLOSEOUT) == 1
        assert reminders.count(_SESSION_END_RITUAL) == 1
        assert ctx.step == 5
        assert ctx.status == "success"
        assert ctx.result == "final answer"
        assert [message["role"] for message in ctx.messages] == ["user", "assistant"] * 5


# 功能：全程无结构化写（纯读）时仪式不触发，一步终止
# 设计：排除仪式在 clean run 上误触发引入额外步骤；同时覆盖 has_structured_mutations
#       的 False 分支
async def test_ritual_clean_run_unaffected() -> None:
    tracker = ActionSemanticsTracker()
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("read_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, tracker=tracker)
    ctx = _ctx()
    await loop.run(ctx)

    assert ctx.status == "success"
    assert ctx.step == 2
    assert _reminder_texts(ctx) == []
    assert tracker.has_structured_mutations() is False


# 功能：剩余步数不足 2（交接一步 + 收尾一步）时仪式不触发，放行终止
# 设计：max_steps=2 时 step1 写、step2 end_turn，若仍注入会把本可成功的 run
#       机械推进 exceeded_max_steps——与 A2 同款预算护栏
async def test_ritual_skipped_at_step_budget_edge() -> None:
    tracker = ActionSemanticsTracker()
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, tracker=tracker)
    ctx = _ctx(max_steps=2)
    await loop.run(ctx)

    assert ctx.status == "success"
    assert sum(1 for t in _reminder_texts(ctx) if t == _SESSION_END_RITUAL) == 0


# 功能：tracker 为 None（子代理 loop 形态）时仪式开启也不产生任何差异
# 设计：子代理 run 不是会话终点，交接应由父 run 收口；断言 dirty end_turn
#       一步终止零注入，防止无 tracker 路径出现 AttributeError 或误拦截
async def test_ritual_inert_without_tracker() -> None:
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, tracker=None)
    ctx = _ctx()
    await loop.run(ctx)

    assert ctx.status == "success"
    assert ctx.step == 2
    assert sum(1 for t in _reminder_texts(ctx) if t == _SESSION_END_RITUAL) == 0
# 功能：仪式开关默认关闭，关闭时与无 tracker 的裸 loop 消息逐条一致（零行为差异）
# 设计：同一响应序列分别用"tracker+仪式关（默认）"与"裸 loop"跑两遍，断言 messages
#       完全相等——KamaEval baseline 逐字节等价约束在本开关上的直接证据
async def test_ritual_disabled_zero_diff() -> None:
    responses = lambda: [  # noqa: E731
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ]
    ctx_off = _ctx()
    loop_off = _make_loop(
        _MockProvider(responses()), session_end_ritual=False,
        tracker=ActionSemanticsTracker(),
    )
    await loop_off.run(ctx_off)
    ctx_plain = _ctx()
    loop_plain = AgentLoop(
        _MockProvider(responses()), _probe_registry(), EventBus(),
    )
    await loop_plain.run(ctx_plain)

    assert ctx_off.messages == ctx_plain.messages
    assert ctx_off.status == ctx_plain.status == "success"


# --- config 开关 ----------------------------------------------------------------


# 功能：[agent] session_end_ritual 能解析布尔开关
# 设计：直接对 KamaConfig 调 _apply_toml，绕过文件系统专注解析映射本身
def test_apply_toml_session_end_ritual() -> None:
    config = KamaConfig()
    _apply_toml(config, {"agent": {"session_end_ritual": True}})
    assert config.agent.session_end_ritual is True
    config2 = KamaConfig()
    _apply_toml(config2, {"agent": {"session_end_ritual": False}})
    assert config2.agent.session_end_ritual is False


# 功能：[agent] session_end_ritual 非布尔值与未知键都硬退出
# 设计：config 层的未知键防线必须覆盖新键，防止拼写错误的开关被静默忽略
def test_apply_toml_rejects_bad_session_end_ritual() -> None:
    with pytest.raises(SystemExit):
        _apply_toml(KamaConfig(), {"agent": {"session_end_ritual": "yes"}})
    with pytest.raises(SystemExit):
        _apply_toml(KamaConfig(), {"agent": {"session_end_rituals": True}})


# 功能：KAMA_SESSION_END_RITUAL 按既有布尔口径覆盖 config
# 设计：与 KAMA_DOOM_LOOP_REMINDER 同口径走 _apply_env；diag_longhorizon 用例
#       靠环境变量开仪式而非改配置文件
def test_apply_env_session_end_ritual(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KAMA_SESSION_END_RITUAL", "true")
    config = KamaConfig()
    _apply_env(config)
    assert config.agent.session_end_ritual is True
