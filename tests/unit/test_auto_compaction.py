"""
两段阶梯式自动压缩单元测试（参考 OpenCode compaction 设计）。

职责：验证默认阈值、Tier 1 确定性剪枝（尾窗保护/最小释放量）、Tier 2 滚动摘要
（头尾原文保留/外存指针/收益检查）、loop 滞回（上次压缩后未翻倍不重压）、
以及压缩后 runner 的 write_compacted 持久化。
架构位置：位于测试层，不参与生产运行。
主要流程：纯函数断言 + 脚本化 provider 驱动 loop/runner，断言消息形态与落盘。
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from kama_claude.core.compact.compactor import Compactor, prune_tool_results
from kama_claude.core.config import KamaConfig
from kama_claude.core.context import ExecutionContext
from kama_claude.core.events.bus import EventBus
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock, UsageStats
from kama_claude.core.loop import AgentLoop
from kama_claude.core.runner import AgentRunner
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore
from kama_claude.core.tools.base import BaseTool, ToolResult
from kama_claude.core.tools.registry import ToolRegistry

# --- helpers -----------------------------------------------------------------


def _now_str() -> str:
    return datetime.now(UTC).isoformat()


def _tc(name: str, inp: dict[str, object], uid: str) -> ToolCallBlock:
    return ToolCallBlock(id=uid, name=name, input=inp)


class _StubTool(BaseTool):
    """按构造参数返回固定内容的桩工具，不触真实 shell/文件系统。"""

    def __init__(self, name: str, content: str = "ok") -> None:
        self.name = name
        self.description = f"stub {name}"
        self.input_schema = {"type": "object", "properties": {}}
        self._content = content

    async def invoke(self, params: dict[str, object]) -> ToolResult:
        return ToolResult(content=self._content)


class _ScriptedProvider:
    """按脚本顺序返回响应，并记录每次调用是否为压缩请求（run_id="compact"）。"""

    def __init__(self, responses: list[LlmResponse]) -> None:
        self._responses = iter(responses)
        self.compaction_calls = 0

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
        if run_id == "compact":
            self.compaction_calls += 1
        return next(self._responses)


def _tool_use_response(uid: str, *, total: int = 3000, pct: float = 0.95) -> LlmResponse:
    # 全量 = input + cache_read + cache_create（provider 修复后的口径）
    return LlmResponse(
        stop_reason="tool_use",
        tool_calls=[_tc("mystery_tool", {}, uid)],
        usage=UsageStats(
            input_tokens=total, output_tokens=10,
            cache_read_input_tokens=0, cache_creation_input_tokens=0,
            context_pct=pct,
        ),
    )


def _summary_response(text: str = "## 1. Original Goal\nbuild the thing") -> LlmResponse:
    return LlmResponse(stop_reason="end_turn", text=text)


def _build_registry(content: str = "ok") -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(_StubTool("mystery_tool", content=content))
    return registry


def _big_prefill(count: int = 10, size: int = 4000) -> list[dict[str, object]]:
    """交替 user/assistant 的预填消息，user 文本足够大以撑起中段估算。"""
    msgs: list[dict[str, object]] = []
    for i in range(count):
        role = "user" if i % 2 == 0 else "assistant"
        body = "y" * size if role == "user" else "a" * 100
        msgs.append({"role": role, "content": body})
    return msgs


# --- 默认配置 -----------------------------------------------------------------


# 功能：auto_threshold 默认 0.8（自动压缩默认开启）
# 设计：0.0 曾导致"机制全在但从未运行"；用默认值断言钉住这次拍板，防止回退
def test_default_auto_threshold_enabled() -> None:
    assert KamaConfig().compaction.auto_threshold == 0.8


# --- Tier 1：确定性剪枝 --------------------------------------------------------


# 功能：尾部保护窗之外的 tool_result 内容被替换为占位符并统计释放量
# 设计：10 条消息、尾窗 6 → 前 4 条可剪；大 tool_result 剪、user 文本不动
def test_prune_replaces_old_tool_outputs() -> None:
    big = "z" * 5000
    msgs: list[dict[str, object]] = [
        {"role": "user", "content": "goal"},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "u1", "content": big}]},
        {"role": "user", "content": "plain user text"},
        {"role": "assistant", "content": "answer"},
        {"role": "user", "content": "m5"}, {"role": "assistant", "content": "m6"},
        {"role": "user", "content": "m7"}, {"role": "assistant", "content": "m8"},
        {"role": "user", "content": "m9"}, {"role": "assistant", "content": "m10"},
    ]
    pruned, freed = prune_tool_results(msgs)
    assert freed == 5000
    block = pruned[1]["content"][0]
    assert "pruned: 5000 chars" in block["content"]
    assert "events.jsonl" in block["content"]
    assert block["tool_use_id"] == "u1"  # 结构保留，只清内容
    assert pruned[2]["content"] == "plain user text"  # 用户文本不动
    assert pruned[9] == msgs[9]  # 尾窗内消息逐字节不变


# 功能：尾窗内的 tool_result 与小于阈值的旧块都不剪
# 设计：保护最近上下文的精确性是剪枝的安全垫语义（OpenCode 40k tokens 垫的等价物）
def test_prune_protects_tail_and_small_blocks() -> None:
    msgs: list[dict[str, object]] = [
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "u1", "content": "z" * 5000}]},
    ]
    for i in range(9):
        role = "user" if i % 2 == 0 else "assistant"
        content = (
            [{"type": "tool_result", "tool_use_id": f"u{i}", "content": "z" * 5000}]
            if role == "user" else "a" * 100
        )
        msgs.append({"role": role, "content": content})
    pruned, freed = prune_tool_results(msgs)
    # cutoff=4 → 可剪 idx 0/1/3（三条各 5000）；idx5 起在尾窗内
    assert freed == 5000 * 3
    assert "pruned" in str(pruned[1]["content"][0]["content"])
    assert "pruned" in str(pruned[3]["content"][0]["content"])
    assert pruned[9]["content"][0]["content"] == "z" * 5000  # 尾窗内不剪


# --- 两段阶梯：compact 主入口 --------------------------------------------------


# 功能：剪枝释放量达标时走 Tier 1，不调用 LLM
# 设计：构造 20k 字符的旧工具输出（>12k 门槛）；provider 记录器证明零压缩调用
async def test_compact_prune_tier(tmp_path: Path) -> None:
    provider = _ScriptedProvider([])
    compactor = Compactor(EventBus(), tmp_path / "sess", "sess-x")
    msgs: list[dict[str, object]] = [
        {"role": "user", "content": "goal"},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "u1", "content": "z" * 20000}]},
        {"role": "user", "content": "m3"}, {"role": "assistant", "content": "m4"},
        {"role": "user", "content": "m5"}, {"role": "assistant", "content": "m6"},
        {"role": "user", "content": "m7"}, {"role": "assistant", "content": "m8"},
        {"role": "user", "content": "m9"}, {"role": "assistant", "content": "m10"},
    ]
    context = ExecutionContext(run_id="r1", goal="g", max_steps=10,
                               prefill_messages=msgs)  # type: ignore[arg-type]
    result = await compactor.compact(context, provider)  # type: ignore[arg-type]
    assert result is not None and result.mode == "prune"
    assert provider.compaction_calls == 0
    assert context.compaction_count == 1
    assert context.last_compaction_total > 0
    assert "pruned: 20000 chars" in str(context.messages[1]["content"][0]["content"])


# 功能：剪枝不足时走 Tier 2 滚动摘要——头尾原文保留、中段被摘要+外存指针替换
# 设计：中段 5 条大消息（估算远大于摘要），断言新形态 [head, summary, tail] 与
# history_*.txt 外存文件，摘要含取回指针
async def test_compact_rolling_summarize(tmp_path: Path) -> None:
    provider = _ScriptedProvider([_summary_response()])
    compactor = Compactor(EventBus(), tmp_path / "sess", "sess-x")
    msgs: list[dict[str, object]] = [{"role": "user", "content": "the goal message"}]
    for i in range(5):
        msgs.append({"role": "user", "content": "y" * 800})
    for i in range(6):
        msgs.append({"role": "assistant", "content": f"tail{i}"})
    context = ExecutionContext(run_id="r1", goal="g", max_steps=10,
                               prefill_messages=msgs)  # type: ignore[arg-type]
    result = await compactor.compact(context, provider)  # type: ignore[arg-type]
    assert result is not None and result.mode == "summarize"
    assert provider.compaction_calls == 1
    # 新形态：head(1) + summary(1) + tail(6)
    assert len(context.messages) == 8
    assert context.messages[0]["content"] == "the goal message"  # 头部原文保留
    summary = str(context.messages[1]["content"])
    assert summary.startswith("[CONTEXT COMPACTION SUMMARY")
    assert "Original Goal" in summary
    assert "history_" in summary and ".txt" in summary  # 外存指针
    assert context.messages[2]["content"] == "tail0"  # 尾部原文保留
    assert context.compaction_count == 1
    assert context.last_compaction_total > 0
    # 摘要与外存文件落盘
    files = {p.name for p in (tmp_path / "sess").iterdir()}
    assert any(n.startswith("summary_") for n in files)
    assert any(n.startswith("history_") for n in files)


# 功能：摘要不比中段小时放弃压缩（负收益检查）
# 设计：B 轮实测琐碎任务上摘要可大于原文；此时压缩反而膨胀上下文，应拒绝
async def test_compact_benefit_check_rejects_negative_summary(tmp_path: Path) -> None:
    provider = _ScriptedProvider([_summary_response()])
    compactor = Compactor(EventBus(), tmp_path / "sess", "sess-x")
    msgs: list[dict[str, object]] = [{"role": "user", "content": "the goal message"}]
    for i in range(5):
        msgs.append({"role": "user", "content": "hi"})  # 中段极小
    for i in range(6):
        msgs.append({"role": "assistant", "content": f"tail{i}"})
    context = ExecutionContext(run_id="r1", goal="g", max_steps=10,
                               prefill_messages=msgs)  # type: ignore[arg-type]
    result = await compactor.compact(context, provider)  # type: ignore[arg-type]
    assert result is None
    assert provider.compaction_calls == 1  # 调了 LLM 但结果被拒
    assert context.compaction_count == 0  # 消息列表未被改动
    assert len(context.messages) == 12


# 功能：消息数不足（无中段）时压缩是无操作
# 设计：防"对短对话硬摘要"；滚动需要 head + 中段 + tail 三段齐备
async def test_compact_too_few_messages_is_noop(tmp_path: Path) -> None:
    provider = _ScriptedProvider([])
    compactor = Compactor(EventBus(), tmp_path / "sess", "sess-x")
    msgs = [{"role": "user", "content": f"m{i}"} for i in range(5)]
    context = ExecutionContext(run_id="r1", goal="g", max_steps=10,
                               prefill_messages=msgs)  # type: ignore[arg-type]
    result = await compactor.compact(context, provider)  # type: ignore[arg-type]
    assert result is None
    assert provider.compaction_calls == 0
    assert context.compaction_count == 0


# --- loop 触发与滞回 -----------------------------------------------------------


# 功能：context_pct 达阈值且消息足够时 loop 触发滚动压缩
# 设计：大预填保证中段存在；断言压缩请求恰好一次、新形态以 [head, summary, tail] 继续
async def test_loop_triggers_rolling_compaction(tmp_path: Path) -> None:
    provider = _ScriptedProvider([
        _tool_use_response("u1"),
        _summary_response(),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = AgentLoop(
        provider, _build_registry(), EventBus(),
        compactor=Compactor(EventBus(), tmp_path / "sess", "sess-x"),
        compact_threshold=0.8,
    )
    context = ExecutionContext(
        run_id="r1", goal="g", max_steps=10, prefill_messages=_big_prefill(10),
    )
    await loop.run(context)
    assert context.status == "success"
    assert provider.compaction_calls == 1
    assert context.compaction_count == 1
    assert context.messages[0]["content"] == _big_prefill(10)[0]["content"]  # head 保留
    assert str(context.messages[1]["content"]).startswith("[CONTEXT COMPACTION SUMMARY")


# 功能：上次压缩后全量 usage 未翻倍前不重复触发（滞回）
# 设计：OpenCode 文档记载"阈值贴近用量会导致每步都压缩"；B 轮实测一次 run 连压 3 次。
# 锚点由压缩器写入 est_after，第二步 usage 未达锚点两倍 → 不再调用压缩 LLM
async def test_loop_hysteresis_prevents_repeated_compaction(tmp_path: Path) -> None:
    provider = _ScriptedProvider([
        _tool_use_response("u1", total=2000),
        _summary_response(),
        _tool_use_response("u2", total=2000),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    loop = AgentLoop(
        provider, _build_registry("x" * 6000), EventBus(),
        compactor=Compactor(EventBus(), tmp_path / "sess", "sess-x"),
        compact_threshold=0.8,
    )
    context = ExecutionContext(
        run_id="r1", goal="g", max_steps=10, prefill_messages=_big_prefill(10),
    )
    await loop.run(context)
    assert context.status == "success"
    # 两次 tool 步都越阈值，但第二步全量(2000) < 锚点(≈7k+)两倍 → 只压缩一次
    assert provider.compaction_calls == 1
    assert context.compaction_count == 1


# --- runner 持久化 -------------------------------------------------------------


# 功能：压缩发生后 runner 以 write_compacted 重写会话线程（旧线程留 .bak）
# 设计：滚动压缩后消息列表不再是 prefill 的延伸；断言 .bak、摘要与 head 原文共存
async def test_runner_persists_compacted_state(tmp_path: Path) -> None:
    provider = _ScriptedProvider([
        _tool_use_response("u1"),
        _summary_response(),
        LlmResponse(stop_reason="end_turn", text="done"),
    ])
    store = SessionStore(tmp_path / "sessions")
    session = Session(
        id="sess-1", mode="chat", status="active",
        title="", created_at=_now_str(), updated_at=_now_str(),
    )
    store.write_meta(session)
    store.append_message("sess-1", "user", "old message")
    for i in range(7):
        role = "assistant" if i % 2 == 0 else "user"
        store.append_message("sess-1", role, "y" * 4000 if role == "user" else "a" * 100)

    runner = AgentRunner(
        KamaConfig(), bus=EventBus(), provider=provider,
        runs_dir=tmp_path / "runs",
    )
    await runner.run_and_capture("goal", run_id="r1", session=session, store=store)

    session_dir = tmp_path / "sessions" / "sess-1"
    backups = list(session_dir.glob("thread_*.jsonl.bak"))
    assert backups, "压缩重写前应备份旧线程"
    content = (session_dir / "thread.jsonl").read_text(encoding="utf-8")
    assert "Original Goal" in content  # 摘要成为线程的一部分
    assert "old message" in content  # 滚动压缩保留 head 原文（不再是全量替换）


# 功能：未发生压缩时 runner 仍走逐条追加路径（旧行为不回归）
# 设计：对照用例——普通 run 的 thread 应包含 prefill 与 run 内新消息，且不产生 .bak
async def test_runner_appends_without_compaction(tmp_path: Path) -> None:
    provider = _ScriptedProvider([LlmResponse(stop_reason="end_turn", text="done")])
    store = SessionStore(tmp_path / "sessions")
    session = Session(
        id="sess-1", mode="chat", status="active",
        title="", created_at=_now_str(), updated_at=_now_str(),
    )
    store.write_meta(session)
    store.append_message("sess-1", "user", "old message")

    runner = AgentRunner(
        KamaConfig(), bus=EventBus(), provider=provider,
        runs_dir=tmp_path / "runs",
    )
    await runner.run_and_capture("goal", run_id="r1", session=session, store=store)

    session_dir = tmp_path / "sessions" / "sess-1"
    backups = list(session_dir.glob("thread_*.jsonl.bak"))
    assert not backups
    content = (session_dir / "thread.jsonl").read_text(encoding="utf-8")
    assert "old message" in content
    assert "done" in content
