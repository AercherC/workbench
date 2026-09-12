"""
后台子代理完成推送（P1）单元测试。

职责：约束 registry 的一次性 drain 语义与成败分类、loop 在 LLM 调用前的
<task-notification> 注入时点与去重，以及配置开关。
架构位置：位于测试层，不参与生产运行。
主要流程：真实 registry 配 asyncio 任务桩验证 drain；stub registry（鸭子类型）
配消息捕获 provider 验证注入进入模型视野；config 解析开关。
"""

from __future__ import annotations

import asyncio

import pytest

from kama_claude.core.config import KamaConfig, _apply_env, _apply_toml
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.loop import AgentLoop
from kama_claude.core.subagent.registry import BackgroundTaskRegistry, CompletedNotification

# --- stubs -------------------------------------------------------------------


class _RecordingProvider:
    """返回预设响应，同时捕获每次 chat 收到的消息快照，验证注入时点。"""

    def __init__(self, responses: list[LlmResponse]) -> None:
        self._responses = iter(responses)
        self.seen_messages: list[list[dict[str, object]]] = []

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
        """记录模型实际看到的消息列表后返回预设响应。"""
        self.seen_messages.append([dict(m) for m in messages])
        return next(self._responses)


class _StubRegistry:
    """按预设批次返回通知的鸭子类型 registry，校验 loop 只依赖 drain_completed 协议。"""

    def __init__(self, batches: list[list[CompletedNotification]]) -> None:
        self._batches = iter(batches)
        self.calls = 0

    def drain_completed(self) -> list[CompletedNotification]:
        self.calls += 1
        return next(self._batches, [])


# --- helpers -----------------------------------------------------------------


def _ctx() -> ExecutionContext:
    return ExecutionContext(run_id="r1", goal="test goal", max_steps=5)


# 造一个已成功完成的子代理上下文
def _success_context(result: str) -> ExecutionContext:
    ctx = _ctx()
    ctx.mark_success()
    ctx.result = result
    return ctx


# --- registry：drain 语义 ------------------------------------------------------


# 功能：验证成功任务被 drain 恰好消费一次，重复 drain 为空
# 设计：消费标记是一次性通知的核心不变式；用真实 asyncio 任务跑到完成再断言
async def test_drain_consumes_once() -> None:
    registry = BackgroundTaskRegistry()
    ctx = _success_context("pong")
    task = asyncio.create_task(asyncio.sleep(0))
    registry.register("bg1", task, ctx, description="ping task")
    await task
    first = registry.drain_completed()
    assert len(first) == 1
    assert first[0].run_id == "bg1"
    assert first[0].status == "success"
    assert first[0].result == "pong"
    assert first[0].description == "ping task"
    assert registry.drain_completed() == []


# 功能：验证运行中的任务不被 drain，完成后下轮可取
# 设计：通知只属于"已完成"任务；挂起任务必须继续等待而非误报
async def test_drain_skips_running_tasks() -> None:
    registry = BackgroundTaskRegistry()
    ctx = _success_context("later")
    gate = asyncio.Event()
    task = asyncio.create_task(gate.wait())
    registry.register("bg1", task, ctx, description="slow")
    assert registry.drain_completed() == []
    gate.set()
    await task
    done = registry.drain_completed()
    assert len(done) == 1 and done[0].status == "success"


# 功能：验证失败/异常/取消三种终态的分类与原因透传
# 设计：模型依赖 status 与 reason 决定是否重派；三类终态必须可区分
async def test_drain_classifies_failure_modes() -> None:
    registry = BackgroundTaskRegistry()

    async def _boom() -> None:
        raise RuntimeError("child exploded")

    failed_ctx = _ctx()
    failed_ctx.mark_failed("exceeded_max_steps")
    boom_task = asyncio.create_task(_boom())
    registry.register("bg-fail", boom_task, failed_ctx, description="doomed")

    cancelled_ctx = _success_context("never")
    cancel_task = asyncio.create_task(asyncio.sleep(10))
    cancel_task.cancel()
    registry.register("bg-cancel", cancel_task, cancelled_ctx, description="doomed too")

    with_failed = asyncio.create_task(asyncio.sleep(0))
    registry.register("bg-status", with_failed, failed_ctx, description="soft fail")

    await asyncio.gather(boom_task, return_exceptions=True)
    await asyncio.gather(cancel_task, return_exceptions=True)
    await with_failed

    by_id = {n.run_id: n for n in registry.drain_completed()}
    assert by_id["bg-fail"].status == "failed"
    assert "child exploded" in by_id["bg-fail"].result
    assert by_id["bg-cancel"].status == "cancelled"
    assert by_id["bg-status"].status == "failed"
    assert "exceeded_max_steps" in by_id["bg-status"].result


# --- loop：注入时点与去重 -------------------------------------------------------


# 把消息历史拍平成文本，便于断言通知块的存在与位置
def _flatten(messages: list[dict[str, object]]) -> str:
    parts: list[str] = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    parts.append(str(block.get("text", "")))
                elif isinstance(block, dict) and block.get("type") == "tool_result":
                    parts.append(str(block.get("content", "")))
    return "\n".join(parts)


# 功能：验证通知在模型看到它之前注入（chat 收到的消息里含 task-notification）
# 设计：直接断言 provider 视野而非仅消息历史——注入的意义就是让模型下一步看到；
# 第一批空、第二批有通知，对应"后台任务在步骤 1 期间完成、步骤 2 开始前送达"
async def test_notification_reaches_model_before_next_llm_call() -> None:
    note = CompletedNotification("bg1", "ping task", "success", "pong")
    registry = _StubRegistry([[], [note]])
    provider = _RecordingProvider([
        LlmResponse(stop_reason="tool_use", tool_calls=[
            ToolCallBlock(id="t1", name="noop", input={}),
        ]),
        LlmResponse(stop_reason="tool_use", tool_calls=[
            ToolCallBlock(id="t2", name="noop", input={}),
        ]),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = AgentLoop(provider, _FakeRegistry(), EventBus(), task_registry=registry)  # type: ignore[arg-type]
    ctx = _ctx()
    await loop.run(ctx)
    assert registry.calls == 3  # 每步 LLM 调用前各扫一次
    assert "<task-notification>" not in _flatten(provider.seen_messages[0])
    assert "<task-notification>" in _flatten(provider.seen_messages[1])
    assert 'run_id=bg1' in _flatten(provider.seen_messages[1])
    assert 'status=success' in _flatten(provider.seen_messages[1])
    assert "ping task" in _flatten(provider.seen_messages[1])
    # 通知只注入一次：终态消息历史里恰好一个通知块
    assert _flatten(ctx.messages).count("<task-notification>") == 1


# 功能：验证失败通知携带原因文本，模型无需查询即可决策
# 设计：失败原因透传是"决定重派还是放弃"的输入；断言 reason 出现在通知块内
async def test_failed_notification_carries_reason() -> None:
    note = CompletedNotification("bg2", "doomed", "failed", "child exploded")
    registry = _StubRegistry([[note], [], []])
    provider = _RecordingProvider([LlmResponse(stop_reason="end_turn", text="ok")])
    loop = AgentLoop(provider, _FakeRegistry(), EventBus(), task_registry=registry)  # type: ignore[arg-type]
    ctx = _ctx()
    await loop.run(ctx)
    flat = _flatten(provider.seen_messages[0])
    assert "status=failed" in flat
    assert "child exploded" in flat


# 功能：验证超长结果按 tool_result 同口径截断，通知块不撑爆上下文
# 设计：通知是"提示 + 片段"，全文留在 run events / agent_result；断言省略标记出现
async def test_notification_result_truncated() -> None:
    note = CompletedNotification("bg3", "big", "success", "x" * 9000)
    registry = _StubRegistry([[note], []])
    provider = _RecordingProvider([
        LlmResponse(stop_reason="end_turn", text="ok"),
    ])
    loop = AgentLoop(provider, _FakeRegistry(), EventBus(), task_registry=registry)  # type: ignore[arg-type]
    ctx = _ctx()
    await loop.run(ctx)
    flat = _flatten(ctx.messages)
    assert "chars omitted" in flat


# 功能：验证 task_registry 为 None（开关关闭）时不注入、零行为差异
# 设计：与 parallel_reads 等开关同一约定——关闭即完全回退旧行为
async def test_no_injection_when_registry_absent() -> None:
    provider = _RecordingProvider([LlmResponse(stop_reason="end_turn", text="ok")])
    loop = AgentLoop(provider, _FakeRegistry(), EventBus(), task_registry=None)  # type: ignore[arg-type]
    ctx = _ctx()
    await loop.run(ctx)
    assert "<task-notification>" not in _flatten(ctx.messages)


# 功能：验证 goal 纯文本消息上的注入就地合并，不产生连续两条 user 消息
# 设计：Anthropic 协议要求角色交替；第一步注入时消息尾是 goal 消息，必须并入而非另起
async def test_injection_merges_into_goal_message() -> None:
    note = CompletedNotification("bg4", "early", "success", "pong")
    registry = _StubRegistry([[note], []])
    provider = _RecordingProvider([LlmResponse(stop_reason="end_turn", text="ok")])
    loop = AgentLoop(provider, _FakeRegistry(), EventBus(), task_registry=registry)  # type: ignore[arg-type]
    ctx = _ctx()
    await loop.run(ctx)
    roles = [m["role"] for m in ctx.messages]
    assert roles == ["user", "assistant"]
    goal_msg = ctx.messages[0]
    kinds = [b["type"] for b in goal_msg["content"]]  # type: ignore[attr-defined]
    assert kinds == ["text", "text"]  # type: ignore[index]


# --- config 开关 ---------------------------------------------------------------


# 功能：验证 [agent] 表能解析 subagent_notify 布尔开关
# 设计：与 parallel_reads/verify_reminder 同一套解析路径，钉住映射本身
def test_apply_toml_subagent_notify_switch() -> None:
    config = KamaConfig()
    _apply_toml(config, {"agent": {"subagent_notify": False}})
    assert config.agent.subagent_notify is False


# 功能：验证 KAMA_SUBAGENT_NOTIFY 环境变量按宽松布尔口径覆盖默认值
# 设计：与 KAMA_PARALLEL_READS 同口径；注入 "0" 应得到 False
def test_apply_env_subagent_notify(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KAMA_SUBAGENT_NOTIFY", "0")
    config = KamaConfig()
    _apply_env(config)
    assert config.agent.subagent_notify is False


# --- loop 测试共用桩 ------------------------------------------------------------


class _FakeRegistry:
    """满足 ToolRegistry 鸭子类型的最小桩（本文件不测工具执行路径）。"""

    def tool_schemas(self) -> list[dict[str, object]]:
        return []

    def get(self, name: str) -> None:
        return None
