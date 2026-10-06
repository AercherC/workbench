"""
AgentLoop act/verify 闭环单元测试。

职责：验证相邻只读段并行执行、非只读调用严格串行、结果按原始顺序回填，
以及写后验证提醒的触发口径（结构化写成功且其后无验证成功才提醒一次）。
架构位置：位于测试层，不参与生产运行；约束 loop 的 act 段行为与语义层判定联动。
主要流程：用语义真名（read_file/bash/write_file）的探针工具桩收集执行次序，
驱动 AgentLoop 运行预设响应序列，断言次序账本、并发峰值与消息中的提醒块。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from kama_claude.core.actions.tracker import ActionSemanticsTracker
from kama_claude.core.config import KamaConfig, _apply_env, _apply_toml
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import (
    _END_VERIFY_REMINDER,
    _VERIFIED_CHANGES_CLOSEOUT,
    AgentLoop,
)
from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.registry import ToolRegistry

# --- stubs -------------------------------------------------------------------


class _MockProvider:
    """Returns canned responses in order; raises exc immediately if given."""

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
    """可配置语义真名的工具桩：记录 start/end 次序账本并统计并发峰值。"""

    description = "probe tool stub"
    input_schema: dict[str, object] = {"type": "object", "properties": {}, "required": []}

    def __init__(
        self,
        name: str,
        ledger: list[str],
        *,
        error: bool = False,
        overlap: dict[str, int] | None = None,
    ) -> None:
        self.name = name
        self._ledger = ledger
        self._error = error
        self._overlap = overlap

    async def invoke(self, params: dict[str, object]) -> ToolResult:
        """记录开始、短暂挂起制造并行观察窗口，再记录结束并返回预设成败。"""
        if self._overlap is not None:
            self._overlap["active"] += 1
            self._overlap["max"] = max(self._overlap["max"], self._overlap["active"])
        self._ledger.append(f"{self.name}:start")
        await asyncio.sleep(0.05)
        self._ledger.append(f"{self.name}:end")
        if self._overlap is not None:
            self._overlap["active"] -= 1
        if self._error:
            return ToolResult(content="boom", is_error=True, error_type="runtime_error")
        return ToolResult(content="ok")


# --- helpers -----------------------------------------------------------------


def _tc(name: str, uid: str, inp: dict[str, object] | None = None) -> ToolCallBlock:
    return ToolCallBlock(id=uid, name=name, input=inp or {})


def _probe_registry(ledger: list[str], overlap: dict[str, int] | None = None) -> ToolRegistry:
    registry = ToolRegistry()
    for name in ("read_file", "bash", "write_file"):
        registry.register(_ProbeTool(name, ledger, overlap=overlap))
    return registry


def _ctx(max_steps: int = 5) -> ExecutionContext:
    return ExecutionContext(run_id="r1", goal="test goal", max_steps=max_steps)


def _make_loop(
    provider: _MockProvider,
    registry: ToolRegistry,
    *,
    parallel_reads: bool = True,
    verify_reminder: bool = True,
    verify_before_end: bool = True,
    tracker: ActionSemanticsTracker | None = None,
) -> AgentLoop:
    return AgentLoop(
        provider, registry, EventBus(),
        parallel_reads=parallel_reads,
        verify_reminder=verify_reminder,
        verify_before_end=verify_before_end,
        semantics_tracker=tracker,
    )  # type: ignore[arg-type]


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


# --- 并行分组与次序保持 -------------------------------------------------------


# 功能：验证相邻只读调用真正并发执行（重叠计数峰值达到 2）
# 设计：两个 read_file 各挂 50ms 观察窗口并在窗口前后维护活跃计数；串行实现峰值只能到 1，
# 并行实现两个协程都在首个 await 前完成自增，峰值 2 是确定性断言，不依赖时序
async def test_consecutive_reads_run_in_parallel() -> None:
    ledger: list[str] = []
    overlap = {"active": 0, "max": 0}
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[
            _tc("read_file", "t1"), _tc("read_file", "t2"),
        ]),
        LlmResponse(stop_reason="end_turn"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger, overlap))
    ctx = _ctx()
    await loop.run(ctx)
    assert overlap["max"] == 2
    assert ctx.status == "success"


# 功能：验证并行段的结果仍按模型给定的原始调用顺序回填上下文
# 设计：两个 read_file 并发完成次序不定，但 tool_result 块的 tool_use_id 必须保持 [t1, t2]，
# 防止"先完成先回填"破坏会话平衡与 TUI 渲染次序
async def test_parallel_reads_preserve_result_order() -> None:
    ledger: list[str] = []
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[
            _tc("read_file", "t1"), _tc("read_file", "t2"),
        ]),
        LlmResponse(stop_reason="end_turn"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger))
    ctx = _ctx()
    await loop.run(ctx)
    tool_result_msg = ctx.messages[2]
    ids = [b["tool_use_id"] for b in tool_result_msg["content"]]  # type: ignore[index,attr-defined]
    assert ids == ["t1", "t2"]


# 功能：验证被非只读调用（bash 黑盒）隔断的只读调用不并入同段，严格按模型给定次序串行
# 设计：账本断言完整的 start/end 交错序列；每个单元素段内次序确定，bash 前后不与读重叠
async def test_read_bash_read_stays_sequential() -> None:
    ledger: list[str] = []
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[
            _tc("read_file", "t1"), _tc("bash", "t2"), _tc("read_file", "t3"),
        ]),
        LlmResponse(stop_reason="end_turn"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger))
    ctx = _ctx()
    await loop.run(ctx)
    assert ledger == [
        "read_file:start", "read_file:end",
        "bash:start", "bash:end",
        "read_file:start", "read_file:end",
    ]


# 功能：验证并行只读段之后的 bash 严格等段内全部读结束才执行
# 设计：[read, read, bash] 下断言 bash:start 晚于两个 read 的 end；并行段边界不得外溢
async def test_bash_waits_for_preceding_read_group() -> None:
    ledger: list[str] = []
    overlap = {"active": 0, "max": 0}
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[
            _tc("read_file", "t1"), _tc("read_file", "t2"), _tc("bash", "t3"),
        ]),
        LlmResponse(stop_reason="end_turn"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger, overlap))
    ctx = _ctx()
    await loop.run(ctx)
    assert overlap["max"] == 2
    assert ledger.index("bash:start") > ledger.index("read_file:end")
    assert ledger.count("read_file:end") == 2


# 功能：验证结构化写把只读段一分为二，写前写后的读不互相并行、不与写并行
# 设计：[read, write_file, read] 全串行实现下账本次序完全确定，排除"读写并行竞态"回归
async def test_write_splits_read_groups() -> None:
    ledger: list[str] = []
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[
            _tc("read_file", "t1"), _tc("write_file", "t2"), _tc("read_file", "t3"),
        ]),
        LlmResponse(stop_reason="end_turn"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger))
    ctx = _ctx()
    await loop.run(ctx)
    assert ledger == [
        "read_file:start", "read_file:end",
        "write_file:start", "write_file:end",
        "read_file:start", "read_file:end",
    ]


# 功能：验证 parallel_reads 开关关闭后退回全串行行为
# 设计：同一 [read, read] 输入断言账本严格串行且并发峰值回落到 1，确认开关真正生效
async def test_parallel_reads_disabled_runs_sequential() -> None:
    ledger: list[str] = []
    overlap = {"active": 0, "max": 0}
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[
            _tc("read_file", "t1"), _tc("read_file", "t2"),
        ]),
        LlmResponse(stop_reason="end_turn"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger, overlap), parallel_reads=False)
    ctx = _ctx()
    await loop.run(ctx)
    assert ledger == [
        "read_file:start", "read_file:end",
        "read_file:start", "read_file:end",
    ]
    assert overlap["max"] == 1


# --- 写后验证提醒 -------------------------------------------------------------


# 功能：验证本步 write_file 成功且无验证时，提醒块注入到 tool_result 所在的同一条 user 消息尾部
# 设计：检查最后一条 user 消息的块结构为 [tool_result, text]，且 text 含 <system-reminder>，
# 同时确认没有另起新消息（保证 Anthropic 与 OpenAI 两种转换路径都合法）
async def test_verify_reminder_injected_after_unverified_write() -> None:
    ledger: list[str] = []
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger))
    ctx = _ctx()
    await loop.run(ctx)
    assert ctx.status == "success"
    # end_turn 之后历史末尾是 assistant 消息；提醒挂在 tool_result 所在的 user 消息（下标 2）
    tool_msg = ctx.messages[2]
    assert tool_msg["role"] == "user"
    blocks = tool_msg["content"]  # type: ignore[attr-defined]
    assert [b["type"] for b in blocks] == ["tool_result", "text"]  # type: ignore[index]
    assert "<system-reminder>" in str(blocks[1]["text"])  # type: ignore[index]
    assert len(_reminder_texts(ctx)) == 1


# 功能：验证写之后的同一步里有成功的验证行为（pytest 命中验证口径）时不注入提醒
# 设计：write_file + bash("pytest -q") 同步串行执行，验证语义层 is_verification 判定联动正确
async def test_verify_reminder_skipped_when_verified_in_same_step() -> None:
    ledger: list[str] = []
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[
            _tc("write_file", "t1"), _tc("bash", "t2", {"command": "pytest -q"}),
        ]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger))
    ctx = _ctx()
    await loop.run(ctx)
    assert _END_VERIFY_REMINDER not in _reminder_texts(ctx)


# 功能：验证工作区变更经成功本地测试后收到一次收尾判断提醒
# 设计：让模型的正常 end_turn 决定结束，提醒不设置额外工具或步骤门槛
async def test_verified_workspace_change_gets_one_closeout_reminder() -> None:
    ledger: list[str] = []
    provider = _MockProvider(
        [
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[
                    _tc("write_file", "write-1"),
                    _tc("bash", "verify-1", {"command": "pytest -q"}),
                ],
            ),
            LlmResponse(
                stop_reason="tool_use",
                tool_calls=[_tc("bash", "verify-2", {"command": "pytest -q"})],
            ),
            LlmResponse(stop_reason="end_turn", text="done"),
        ]
    )
    loop = _make_loop(
        provider,
        _probe_registry(ledger),
        tracker=ActionSemanticsTracker(),
    )
    context = _ctx()

    await loop.run(context)

    reminders = _reminder_texts(context)
    assert reminders.count(_VERIFIED_CHANGES_CLOSEOUT) == 1
    assert context.status == "success"
    assert context.result == "done"


# 功能：验证写之后只有非验证 bash（如 ls）时仍然注入提醒
# 设计：排除"任意 bash 都算验证"的误口径——验证判定只认 VERIFICATION_HINTS 命中
async def test_verify_reminder_after_failed_verification() -> None:
    ledger: list[str] = []
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[
            _tc("write_file", "t1"), _tc("bash", "t2", {"command": "ls"}),
        ]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger))
    ctx = _ctx()
    await loop.run(ctx)
    assert len(_reminder_texts(ctx)) == 1


# 功能：验证写工具调用失败（is_error）时不注入提醒——没有产生实际改动
# 设计：write_file 桩返回错误结果，确认提醒判定以"成功的结构化写"为前提而非仅看调用存在
async def test_no_reminder_when_write_failed() -> None:
    ledger: list[str] = []
    registry = ToolRegistry()
    registry.register(_ProbeTool("write_file", ledger, error=True))
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, registry)
    ctx = _ctx()
    await loop.run(ctx)
    assert _reminder_texts(ctx) == []


# 功能：验证 verify_reminder 开关关闭后完全不注入提醒
# 设计：默认会触发提醒的 write-only 步骤在开关关闭下提醒数为 0，确认开关生效
async def test_no_reminder_when_switch_off() -> None:
    ledger: list[str] = []
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger), verify_reminder=False)
    ctx = _ctx()
    await loop.run(ctx)
    assert _reminder_texts(ctx) == []


# 功能：验证提醒按步骤触发——写步骤提醒一次后，后续纯读步骤不再重复提醒
# 设计：两步序列 [write] → [read]，统计全消息历史的提醒块数恒为 1，
# 排除"每个后续步骤都追提醒"的打扰式实现
async def test_reminder_not_repeated_on_next_read_step() -> None:
    ledger: list[str] = []
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("read_file", "t2")]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger))
    ctx = _ctx()
    await loop.run(ctx)
    assert len(_reminder_texts(ctx)) == 1


# --- 与语义 tracker 的联动 ----------------------------------------------------


# 功能：验证并行段 + 写 + 验证的混合步骤在 tracker 中得到正确计数（挂载点迁移无回归）
# 设计：_run_call 迁移后 started/finished 仍成对触发；用真实 ActionSemanticsTracker 断言
# structured_mutations/verification_events 与 verified_since_mutation，覆盖语义记录口径
async def test_tracker_counts_mixed_step() -> None:
    ledger: list[str] = []
    tracker = ActionSemanticsTracker()
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[
            _tc("read_file", "t1"), _tc("read_file", "t2"),
            _tc("write_file", "t3"), _tc("bash", "t4", {"command": "pytest -q"}),
        ]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger), tracker=tracker)
    ctx = _ctx()
    await loop.run(ctx)
    snap = tracker.snapshot()
    assert snap.structured_mutations == 1
    assert snap.verification_events == 1
    assert snap.verified_since_mutation is True
    assert snap.dirty is True
    # 验证成功清掉 A2 未验证标记：tracker 查询接口在闭环消费方的首个用例
    assert tracker.mutated_without_verify() is False


# --- 终止前验证提醒（A2，end_turn 分支） ---------------------------------------


# 汇总消息历史里匹配指定提醒文本的块数（step 级与 end 级提醒并存时按文本区分）
def _reminder_count(ctx: ExecutionContext, text: str) -> int:
    return sum(1 for t in _reminder_texts(ctx) if t == text)


# 功能：验证 dirty run 的首次 end_turn 被拦下注入提醒并多走一步，第二次 end_turn 仍 dirty 也放行
# 设计：写步骤后模型连续两次 end_turn（中间无验证），断言 success、步数 3、end 级提醒恰好一条，
# 且消息角色保持 user/assistant 严格交替——防死循环（每 run 一次）与协议合法性的联合护栏
async def test_end_turn_reminder_blocks_once_then_passes() -> None:
    ledger: list[str] = []
    tracker = ActionSemanticsTracker()
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="done"),
        LlmResponse(stop_reason="end_turn", text="done for real"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger), tracker=tracker)
    ctx = _ctx()
    await loop.run(ctx)
    assert ctx.status == "success"
    assert ctx.step == 3
    # 第二次 end_turn 时 run 仍 dirty：放行终止，未验证事实留给 tracker 快照与 eval 对账
    assert tracker.mutated_without_verify() is True
    assert _reminder_count(ctx, _END_VERIFY_REMINDER) == 1
    roles = [m["role"] for m in ctx.messages]
    assert roles == ["user", "assistant", "user", "assistant", "user", "assistant"]


# 功能：验证 run 内已验证（dirty 被验证清除）时 end_turn 一步直接终止不提醒
# 设计：写 + bash pytest 同步完成验证后 end_turn；确认提醒只看 mutated_without_verify，
# 正常走完 act/verify 闭环的 run 不付出额外步骤
async def test_end_turn_verified_terminates_immediately() -> None:
    ledger: list[str] = []
    tracker = ActionSemanticsTracker()
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[
            _tc("write_file", "t1"), _tc("bash", "t2", {"command": "pytest -q"}),
        ]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger), tracker=tracker)
    ctx = _ctx()
    await loop.run(ctx)
    assert ctx.status == "success"
    assert ctx.step == 2
    assert _reminder_count(ctx, _END_VERIFY_REMINDER) == 0


# 功能：验证同一路径 read-back 后 A2 直接放行，不再额外拉起验证 step
# 设计：写入使用相对路径、读取使用 workspace 下绝对路径，覆盖真实 Smoke Test 的路径形态；
#       step=3 表示 write/read/final 三步，若 A2 误判则会变成额外的一轮模型调用
async def test_same_path_readback_avoids_extra_finalization_step(tmp_path: Path) -> None:
    ledger: list[str] = []
    tracker = ActionSemanticsTracker(workspace=tmp_path)
    provider = _MockProvider([
        LlmResponse(
            stop_reason="tool_use",
            tool_calls=[_tc("write_file", "t1", {"path": ".\\value.txt"})],
        ),
        LlmResponse(
            stop_reason="tool_use",
            tool_calls=[_tc("read_file", "t2", {"path": str(tmp_path / "value.txt")})],
        ),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger), tracker=tracker)
    ctx = _ctx()

    await loop.run(ctx)

    assert ctx.status == "success"
    assert ctx.step == 3
    assert tracker.mutated_without_verify() is False
    assert _reminder_count(ctx, _END_VERIFY_REMINDER) == 0


# 功能：验证全程无结构化写（clean）时 end_turn 不受任何影响
# 设计：纯读步骤后 end_turn 一步终止；排除提醒逻辑在无关 run 上误触发引入额外步骤的可能
async def test_end_turn_clean_run_unaffected() -> None:
    ledger: list[str] = []
    tracker = ActionSemanticsTracker()
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("read_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger), tracker=tracker)
    ctx = _ctx()
    await loop.run(ctx)
    assert ctx.status == "success"
    assert ctx.step == 2
    assert _reminder_texts(ctx) == []


# 功能：验证开关关闭后 dirty end_turn 与无 tracker 场景消息逐条一致（零行为差异）
# 设计：同一响应序列分别用"tracker+开关关"与"无 tracker"跑两遍，断言 messages 完全相等——
# 这是 KamaEval baseline 逐字节等价约束在 end_turn 分支上的直接证据
async def test_end_turn_reminder_disabled_zero_diff() -> None:
    responses = lambda: [  # noqa: E731
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ]
    ctx_off = _ctx()
    loop_off = _make_loop(
        _MockProvider(responses()), _probe_registry([]), verify_before_end=False,
        tracker=ActionSemanticsTracker(),
    )
    await loop_off.run(ctx_off)
    ctx_plain = _ctx()
    loop_plain = _make_loop(_MockProvider(responses()), _probe_registry([]))
    await loop_plain.run(ctx_plain)
    assert ctx_off.messages == ctx_plain.messages
    assert ctx_off.status == ctx_plain.status == "success"
    assert _reminder_count(ctx_off, _END_VERIFY_REMINDER) == 0


# 功能：验证剩余步数不足 2（验证一步+收尾一步）时不触发提醒，放行终止
# 设计：max_steps=2 时 step1 写、step2 end_turn，若仍注入会把本可成功的 run 推进
# exceeded_max_steps；断言无 end 级提醒且 success，锁定剩余步数守卫
async def test_end_turn_reminder_skipped_at_step_budget_edge() -> None:
    ledger: list[str] = []
    tracker = ActionSemanticsTracker()
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger), tracker=tracker)
    ctx = _ctx(max_steps=2)
    await loop.run(ctx)
    assert ctx.status == "success"
    assert _reminder_count(ctx, _END_VERIFY_REMINDER) == 0


# 功能：验证 tracker 为 None（子代理 loop 形态）时开关默认开启也不产生任何差异
# 设计：子代理 loop 不挂 tracker，A2 判定天然失活；断言 dirty end_turn 一步终止零注入，
# 防止"开关开了但 tracker 缺失"路径出现 AttributeError 或误拦截
async def test_end_turn_reminder_inert_without_tracker() -> None:
    ledger: list[str] = []
    provider = _MockProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[_tc("write_file", "t1")]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = _make_loop(provider, _probe_registry(ledger))
    ctx = _ctx()
    await loop.run(ctx)
    assert ctx.status == "success"
    assert ctx.step == 2
    assert _reminder_count(ctx, _END_VERIFY_REMINDER) == 0


# --- ExecutionContext.append_step_note ---------------------------------------


# 功能：验证 append_step_note 追加到末尾 tool_result 消息内而不另起新消息
# 设计：构造 assistant(tool_use) + user(tool_result) 后追加备注，断言块类型序列 [tool_result, text]
async def test_append_step_note_appends_to_tool_result_message() -> None:
    ctx = _ctx()
    ctx.add_assistant_message([{"type": "tool_use", "id": "t1", "name": "x", "input": {}}])
    ctx.add_tool_result("t1", "out")
    ctx.append_step_note("note1")
    last = ctx.messages[-1]
    assert last["role"] == "user"
    assert [b["type"] for b in last["content"]] == ["tool_result", "text"]  # type: ignore[attr-defined]


# 功能：验证尾随消息是 assistant 时 append_step_note 才另起 user 消息（唯一新建分支）
# 设计：user 尾（含 goal 纯文本）一律就地合并以维持角色交替；只有 assistant 尾需要新建，
# 排除"任何情况都新建消息"的回归——那会制造连续 user 消息违反 Anthropic 协议
async def test_append_step_note_starts_new_message_when_needed() -> None:
    ctx = _ctx()
    ctx.add_assistant_message([{"type": "text", "text": "hi"}])
    ctx.append_step_note("standalone")
    assert ctx.messages[-1] == {
        "role": "user",
        "content": [{"type": "text", "text": "standalone"}],
    }


# 功能：验证 goal 纯文本消息上的备注就地升级为块列表合并
# 设计：与完成推送共用该方法；断言 [原文本, 备注] 两个 text 块同处一条 user 消息
async def test_append_step_note_merges_into_goal_string() -> None:
    ctx = _ctx()
    ctx.append_step_note("note1")
    assert ctx.messages[-1]["role"] == "user"
    blocks = ctx.messages[-1]["content"]  # type: ignore[attr-defined]
    assert [b["type"] for b in blocks] == ["text", "text"]  # type: ignore[index]
    assert blocks[0]["text"] == "test goal"  # type: ignore[index]


# --- config 开关 --------------------------------------------------------------


# 功能：验证 [agent] 表能解析 parallel_reads / verify_reminder / verify_before_end 布尔开关
# 设计：直接对 KamaConfig 调 _apply_toml，绕过文件系统与全局配置读取，专注解析映射本身
def test_apply_toml_agent_behavior_switches() -> None:
    config = KamaConfig()
    _apply_toml(config, {"agent": {
        "parallel_reads": False, "verify_reminder": False, "verify_before_end": False,
    }})
    assert config.agent.parallel_reads is False
    assert config.agent.verify_reminder is False
    assert config.agent.verify_before_end is False


# 功能：验证 [agent] 未知键与非布尔值都会硬退出
# 设计：config 层的未知键防线必须覆盖新键，防止拼写错误的开关被静默忽略
def test_apply_toml_rejects_bad_agent_switches() -> None:
    with pytest.raises(SystemExit):
        _apply_toml(KamaConfig(), {"agent": {"parallel_read": False}})
    with pytest.raises(SystemExit):
        _apply_toml(KamaConfig(), {"agent": {"parallel_reads": "yes"}})


# 功能：验证 KAMA_PARALLEL_READS / KAMA_VERIFY_REMINDER / KAMA_VERIFY_BEFORE_END 按既有布尔口径覆盖
# 设计：monkeypatch 注入 "0"/"false"，复用 _apply_env 对行为开关的宽松布尔解析口径
def test_apply_env_behavior_switches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KAMA_PARALLEL_READS", "0")
    monkeypatch.setenv("KAMA_VERIFY_REMINDER", "false")
    monkeypatch.setenv("KAMA_VERIFY_BEFORE_END", "0")
    config = KamaConfig()
    _apply_env(config)
    assert config.agent.parallel_reads is False
    assert config.agent.verify_reminder is False
    assert config.agent.verify_before_end is False
