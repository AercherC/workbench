"""
RepetitionGuard（doom-loop L1）单元测试。

职责：验证严格连续同键判定、异键重置、参数规范化、每键节流、成败都计数与 loop 注入路径。
架构位置：位于测试层，不参与生产运行；约束 core/loop_guard.py 的判定口径与 AgentLoop 联动。
主要流程：guard 单元测试直接驱动 observe 序列断言返回值；loop 集成用探针工具桩 +
预设响应驱动 AgentLoop，断言 <system-reminder> 文本块的出现次数与落点消息。
"""

from __future__ import annotations

import asyncio

import pytest

from kama_claude.core.config import KamaConfig, _apply_env, _apply_toml
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import AgentLoop
from kama_claude.core.loop_guard import DOOM_LOOP_REMINDER, RepetitionGuard
from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.registry import ToolRegistry

# --- stubs -------------------------------------------------------------------


class _MockProvider:
    """Returns canned responses in order; raises StopIteration when exhausted."""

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
        """返回预设模型响应，用于隔离真实网络调用。"""
        return next(self._responses)


class _ProbeTool(BaseTool):
    """可配置语义真名的工具桩：返回预设成败，不产生真实副作用。"""

    description = "probe tool stub"
    input_schema: dict[str, object] = {"type": "object", "properties": {}, "required": []}

    def __init__(self, name: str, *, error: bool = False) -> None:
        self.name = name
        self._error = error

    async def invoke(self, params: dict[str, object]) -> ToolResult:
        """短暂挂起后返回预设成败（错误结果不带任何验证语义）。"""
        await asyncio.sleep(0.01)
        if self._error:
            return ToolResult(content="boom", is_error=True, error_type="runtime_error")
        return ToolResult(content="ok")


# --- helpers -----------------------------------------------------------------


def _tc(name: str, uid: str, inp: dict[str, object] | None = None) -> ToolCallBlock:
    return ToolCallBlock(id=uid, name=name, input=inp or {})


def _probe_registry(*, error: bool = False) -> ToolRegistry:
    registry = ToolRegistry()
    for name in ("read_file", "bash", "write_file"):
        registry.register(_ProbeTool(name, error=error))
    return registry


def _ctx(max_steps: int = 8) -> ExecutionContext:
    return ExecutionContext(run_id="r1", goal="test goal", max_steps=max_steps)


def _make_loop(
    provider: _MockProvider,
    registry: ToolRegistry,
    *,
    loop_guard: RepetitionGuard | None = None,
) -> AgentLoop:
    return AgentLoop(provider, registry, EventBus(), loop_guard=loop_guard)  # type: ignore[arg-type]


# 汇总消息历史里所有 <system-reminder> 文本块内容
def _reminder_texts(ctx: ExecutionContext) -> list[str]:
    out: list[str] = []
    for msg in ctx.messages:
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if (
                isinstance(block, dict)
                and block.get("type") == "text"
                and "<system-reminder>" in str(block.get("text", ""))
            ):
                out.append(str(block["text"]))
    return out


# --- RepetitionGuard 单元口径 -------------------------------------------------


# 功能：验证严格连续同键 3 次才触发，前 2 次返回 None
# 设计：直接驱动 observe 序列断言返回值；阈值口径（≥3）是 doom-loop L1 的核心参数，
# 边界（2 次不触发、3 次触发）必须锁死
def test_guard_fires_on_third_consecutive() -> None:
    guard = RepetitionGuard()
    assert guard.observe("read_file", {"path": "a.txt"}) is None
    assert guard.observe("read_file", {"path": "a.txt"}) is None
    assert guard.observe("read_file", {"path": "a.txt"}) == DOOM_LOOP_REMINDER


# 功能：验证异键调用打断连续计数（A,B,A,B,… 永不触发；A,A,B 后 A 重新从 1 计数）
# 设计：间隔式循环是设计的明确留白（signature 滑窗属 Recovery 阶段），L1 只认严格连续，
# 交错序列必须零提醒
def test_guard_resets_on_different_key() -> None:
    guard = RepetitionGuard()
    for i in range(4):
        assert guard.observe("read_file", {"path": "a.txt"}) is None
        assert guard.observe("read_file", {"path": "b.txt"}) is None
    # A,A,B,A：B 打断后 A 的连续性归零
    assert guard.observe("read_file", {"path": "c.txt"}) is None
    assert guard.observe("read_file", {"path": "a.txt"}) is None
    assert guard.observe("read_file", {"path": "a.txt"}) is None
    assert guard.observe("read_file", {"path": "a.txt"}) == DOOM_LOOP_REMINDER


# 功能：验证同工具不同参数视为不同键（bash 取 command.strip()，其余 sort_keys JSON）
# 设计：参数规范化是键定义的一半；bash 尾随空白命令是同一意图（须并键），
# 而不同命令/不同 path 是不同意图（须分键），两类方向都要锁住
def test_guard_param_normalization() -> None:
    guard = RepetitionGuard()
    # bash：strip 后同命令计为同键，第 3 次触发
    assert guard.observe("bash", {"command": "pytest -q"}) is None
    assert guard.observe("bash", {"command": "pytest -q  "}) is None
    assert guard.observe("bash", {"command": "pytest -q"}) == DOOM_LOOP_REMINDER
    # 不同命令是异键：重置后不触发
    assert guard.observe("bash", {"command": "ls"}) is None
    # 非 bash 工具：sort_keys JSON 规范化，同参数并键
    guard2 = RepetitionGuard()
    assert guard2.observe("write_file", {"path": "x", "content": "hi"}) is None
    assert guard2.observe("write_file", {"content": "hi", "path": "x"}) is None
    assert guard2.observe("write_file", {"path": "x", "content": "hi"}) == DOOM_LOOP_REMINDER
    # 内容差异是异键
    assert guard2.observe("write_file", {"path": "x", "content": "yo"}) is None


# 功能：验证改用另一条命令操作同一目标时打断重复命令计数
# 设计：守卫按规范化后的工具参数识别连续调用，不推断命令的文件副作用
def test_guard_changed_command_same_target_starts_new_streak() -> None:
    guard = RepetitionGuard()
    original = {"command": "cp source.py target.py"}
    revised = {"command": "install -m 644 source.py target.py"}
    assert guard.observe("bash", original) is None
    assert guard.observe("bash", original) is None
    assert guard.observe("bash", revised) is None
    assert guard.observe("bash", revised) is None
    assert guard.observe("bash", revised) == DOOM_LOOP_REMINDER


# 功能：验证同一键每次 run 最多提醒一次（节流），异键打断后返回同键也不再提醒
# 设计：提醒本身不能成为新循环——这是防"提醒死循环"的关键口径；持续重复是 L2/L3
# 的升级信号，由跑批触发率判定，L1 不重复打扰
def test_guard_throttles_per_key() -> None:
    guard = RepetitionGuard()
    for _ in range(2):
        assert guard.observe("bash", {"command": "ls"}) is None
    assert guard.observe("bash", {"command": "ls"}) == DOOM_LOOP_REMINDER
    # 键未变，继续重复：不再提醒
    assert guard.observe("bash", {"command": "ls"}) is None
    assert guard.observe("bash", {"command": "ls"}) is None
    # 异键打断再回到原键：该键本 run 已提醒过，仍不重复
    assert guard.observe("bash", {"command": "pwd"}) is None
    assert guard.observe("bash", {"command": "ls"}) is None
    # 新键达到阈值照常触发（节流按键独立）
    for _ in range(2):
        assert guard.observe("bash", {"command": "pwd"}) is None
    assert guard.observe("bash", {"command": "pwd"}) == DOOM_LOOP_REMINDER


# --- loop 集成：注入路径 -------------------------------------------------------


# 功能：验证跨步骤同键重复在第 3 步注入提醒，且落在该步 tool_result 所在的 user 消息内
# 设计：真实接线场景（guard 注入 AgentLoop）；断言 DOOM_LOOP_REMINDER 恰好出现一次，
# 并确认提醒与第 3 步的 tool_result 同消息（append_step_note 合并路径）
async def test_loop_injects_doom_reminder_on_third_repeat() -> None:
    responses = [
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("read_file", "t1", {"path": "a"})]),
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("read_file", "t2", {"path": "a"})]),
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("read_file", "t3", {"path": "a"})]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ]
    ctx = _ctx()
    loop = _make_loop(_MockProvider(responses), _probe_registry(), loop_guard=RepetitionGuard())
    await loop.run(ctx)
    assert ctx.status == "success"
    assert _reminder_texts(ctx).count(DOOM_LOOP_REMINDER) == 1
    # 提醒挂在第 3 步的 tool_result 消息（含 t3 的那条 user 消息）里
    hit = [
        m for m in ctx.messages
        if isinstance(m.get("content"), list)
        and any(
            isinstance(b, dict) and b.get("type") == "tool_result"
            and b.get("tool_use_id") == "t3" for b in m["content"]
        )
    ]
    assert len(hit) == 1
    assert any(
        isinstance(b, dict) and b.get("text") == DOOM_LOOP_REMINDER
        for b in hit[0]["content"]  # type: ignore[attr-defined]
    )


# 功能：验证单步内并行段（相邻纯读 gather）同键 3 次也能触发——提交时观察与完成次序无关
# 设计：三个同键 read 并行提交，观察全部发生在执行前（次序=模型给定次序），
# 排除"并行完成乱序导致漏计"的实现回归
async def test_loop_doom_observation_parallel_safe() -> None:
    responses = [
        LlmResponse(stop_reason="tool_use", tool_calls=[
            _tc("read_file", "t1", {"path": "a"}),
            _tc("read_file", "t2", {"path": "a"}),
            _tc("read_file", "t3", {"path": "a"}),
        ]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ]
    ctx = _ctx()
    loop = _make_loop(_MockProvider(responses), _probe_registry(), loop_guard=RepetitionGuard())
    await loop.run(ctx)
    assert ctx.status == "success"
    assert _reminder_texts(ctx).count(DOOM_LOOP_REMINDER) == 1


# 功能：验证失败调用同样计数——3 次同键失败 bash 触发提醒（成败都计数口径）
# 设计：反复重跑同一条失败命令是最典型的 doom 形态；探针桩返回 is_error，
# 排除"只数成功调用"的错误实现（与 tracker 失败链正交的 guard 独立口径）
async def test_loop_doom_counts_failures() -> None:
    responses = [
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("bash", "t1", {"command": "boom"})]),
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("bash", "t2", {"command": "boom"})]),
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("bash", "t3", {"command": "boom"})]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ]
    ctx = _ctx()
    loop = _make_loop(
        _MockProvider(responses), _probe_registry(error=True), loop_guard=RepetitionGuard(),
    )
    await loop.run(ctx)
    assert ctx.status == "success"
    assert _reminder_texts(ctx).count(DOOM_LOOP_REMINDER) == 1


# 功能：验证未达阈值的 guard 存在与 guard 缺失的 loop 消息逐条一致（零行为差异）
# 设计：guard 是可选协作者，未触发时必须是纯观察者——同响应序列两遍跑断言 messages
# 完全相等，保护既有 baseline 不受挂载本身影响
async def test_loop_silent_guard_is_zero_diff() -> None:
    responses = lambda: [  # noqa: E731
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("read_file", "t1", {"path": "a"})]),
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("read_file", "t2", {"path": "b"})]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ]
    ctx_plain = _ctx()
    loop_plain = _make_loop(_MockProvider(responses()), _probe_registry())
    await loop_plain.run(ctx_plain)
    ctx_guarded = _ctx()
    loop_guarded = _make_loop(
        _MockProvider(responses()), _probe_registry(), loop_guard=RepetitionGuard(),
    )
    await loop_guarded.run(ctx_guarded)
    assert ctx_plain.messages == ctx_guarded.messages
    assert ctx_guarded.status == ctx_plain.status == "success"


# --- config 开关 --------------------------------------------------------------


# 功能：验证 [agent] 表能解析 doom_loop_reminder 布尔开关
# 设计：直接对 KamaConfig 调 _apply_toml，绕过文件系统与全局配置读取，专注解析映射本身
def test_apply_toml_doom_loop_switch() -> None:
    config = KamaConfig()
    _apply_toml(config, {"agent": {"doom_loop_reminder": False}})
    assert config.agent.doom_loop_reminder is False


# 功能：验证 [agent] 未知键与非布尔值都会硬退出
# 设计：config 层的未知键防线必须覆盖新键，防止拼写错误的开关被静默忽略
def test_apply_toml_rejects_bad_doom_loop_switch() -> None:
    with pytest.raises(SystemExit):
        _apply_toml(KamaConfig(), {"agent": {"doom_loop": False}})
    with pytest.raises(SystemExit):
        _apply_toml(KamaConfig(), {"agent": {"doom_loop_reminder": "yes"}})


# 功能：验证 KAMA_DOOM_LOOP_REMINDER 环境变量按既有布尔口径覆盖默认值
# 设计：monkeypatch 注入 "0"，复用 _apply_env 的宽松布尔解析，确认与 KAMA_VERIFY_REMINDER 同口径
def test_apply_env_doom_loop_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KAMA_DOOM_LOOP_REMINDER", "0")
    config = KamaConfig()
    _apply_env(config)
    assert config.agent.doom_loop_reminder is False
