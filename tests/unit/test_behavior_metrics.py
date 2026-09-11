"""
Agent 行为指标单元测试。

职责：验证 Eval 侧三个行为指标（failure_repeat_rate / recovery_rate / early_stop_count）口径正确、
      空输入与去重边界安全，并能在真实 AgentRunner 产出的 events.jsonl 上算出正确数值。
架构位置：位于测试层，不参与生产运行；用于约束 behavior_metrics 模块的公开行为与指标口径。
主要流程：先用合成事件流做表驱动断言，再跑一次真实 AgentRunner 管线并直接对它落盘的事件文件求指标。
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from kama_claude.core.config import KamaConfig
from kama_claude.core.events.behavior_metrics import (
    BehaviorMetrics,
    compute_file_metrics,
    compute_metrics,
    load_events,
)
from kama_claude.core.events.bus import EventBus
from kama_claude.core.events.observer import Observer
from kama_claude.core.llm.types import LlmResponse, ToolCallBlock
from kama_claude.core.runner import AgentRunner
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore
from kama_claude.core.tools import invocation

# --- 事件构造 helpers ---------------------------------------------------------


def _run_started(run_id: str) -> dict[str, object]:
    """构造一条 run.started 事件字典。"""
    return {"type": "run.started", "run_id": run_id, "goal": "g", "ts": "t"}


def _run_finished(run_id: str, status: str = "success") -> dict[str, object]:
    """构造一条 run.finished 事件字典。"""
    return {"type": "run.finished", "run_id": run_id, "status": status, "steps": 1, "ts": "t"}


def _failed(run_id: str, tool_use_id: str) -> dict[str, object]:
    """构造一条 tool.call_failed 事件字典。"""
    return {
        "type": "tool.call_failed",
        "run_id": run_id,
        "tool_use_id": tool_use_id,
        "tool_name": "bash",
        "error_class": "runtime_error",
        "error_message": "boom",
        "elapsed_ms": 1,
        "attempt": 1,
        "ts": "t",
    }


def _observer(run_id: str, warning: str) -> dict[str, object]:
    """构造一条 agent.observer 事件字典。"""
    return {
        "type": "agent.observer",
        "run_id": run_id,
        "diagnostics": {"warning": warning, "severity": "medium", "metrics": {}},
    }


# --- 1. 指标口径 -------------------------------------------------------------


# 功能：验证 CTX02 现场（单一 run 内反复失败）的 failure_repeat_rate 为 1.0
# 设计：合成 1 个 run + 3 次不同调用失败 + 1 条 repeated_failure 诊断；
#       同时喂入同一调用的重试重复事件，确认分母按调用去重后比例仍是 1.0 而不是被稀释
def test_failure_repeat_rate_full_when_run_kept_failing() -> None:
    events = [
        _run_started("r1"),
        _failed("r1", "a1"),
        _failed("r1", "a2"),
        # 同一调用的重试事件（共享 uid），不得虚增分母
        _failed("r1", "a3"),
        _failed("r1", "a3"),
        _failed("r1", "a3"),
        _observer("r1", "repeated_failure"),
        _run_finished("r1", "failed"),
    ]

    metrics = compute_metrics(events)

    assert metrics.runs == 1
    assert metrics.runs_with_failure == 1
    assert metrics.failure_repeat_rate == 1.0


# 功能：验证真实冒烟现场（失败一次后改用别的工具成功）的 recovery_rate 为 1.0 且不误报重复失败
# 设计：这条形状直接来自真机 daemon 跑出来的事件（read_file 失败 → list_dir 成功），
#       断言"能恢复"与"没病态"两个信号互不串味
def test_recovery_rate_full_for_single_failure_then_success() -> None:
    events = [
        _run_started("r1"),
        _failed("r1", "a1"),
        _failed("r1", "a1"),
        _failed("r1", "a1"),
        _observer("r1", "recovery_success"),
        _run_finished("r1", "success"),
    ]

    metrics = compute_metrics(events)

    assert metrics.recovery_rate == 1.0
    assert metrics.failure_repeat_rate == 0.0
    assert metrics.early_stop_count == 0


# 功能：验证多个 run 混合时的比例口径（一半重复失败、一半恢复）
# 设计：2 个出过失败的 run 中，r1 触发 repeated_failure、r2 触发 recovery_success，
#       断言两个 rate 各为 0.5，锁定分母是"有失败的 run 数"而不是"全部 run 数"
def test_rates_use_failing_runs_as_denominator() -> None:
    events = [
        _run_started("r1"),
        _failed("r1", "a1"),
        _observer("r1", "repeated_failure"),
        _run_finished("r1", "failed"),
        _run_started("r2"),
        _failed("r2", "b1"),
        _observer("r2", "recovery_success"),
        _run_finished("r2", "success"),
        # 健康 run：不得进入分母
        _run_started("r3"),
        _run_finished("r3", "success"),
    ]

    metrics = compute_metrics(events)

    assert metrics.runs == 3
    assert metrics.runs_with_failure == 2
    assert metrics.failure_repeat_rate == 0.5
    assert metrics.recovery_rate == 0.5


# 功能：验证同一 run 内重复上报诊断时，分子按 run 去重（比例不会超过 1）
# 设计：长链失败会在阈值整数倍处多次上报 repeated_failure，若分子按事件计数，
#       failure_repeat_rate 会算出 3.0 这种非法比例；这条用例把它钉在 1.0 以内
def test_denominator_and_numerator_are_deduplicated_per_run() -> None:
    events = [
        _run_started("r1"),
        _failed("r1", "a1"),
        _observer("r1", "repeated_failure"),
        _observer("r1", "repeated_failure"),
        _observer("r1", "repeated_failure"),
        _run_finished("r1", "failed"),
    ]

    metrics = compute_metrics(events)

    assert metrics.repeated_failure_runs == 1
    assert metrics.failure_repeat_rate == 1.0
    assert 0.0 <= metrics.failure_repeat_rate <= 1.0


# 功能：验证 early_stop_count 按事件计数（需求明确命名为 count 而非 rate）
# 设计：同一 run 内两次提前结束诊断应计为 2，与另外两个 rate 的"按 run 去重"口径刻意不同
def test_early_stop_count_counts_events_not_runs() -> None:
    events = [
        _run_started("r1"),
        _observer("r1", "possible_early_stop"),
        _observer("r1", "possible_early_stop"),
    ]

    assert compute_metrics(events).early_stop_count == 2


# --- 2. 边界：空输入与残缺输入 -----------------------------------------------


# 功能：验证空事件流不抛 ZeroDivisionError，且所有指标为 0
# 设计：分母为 0 是最容易被忽略的崩溃点；同时覆盖"有失败但没挂观测器"（Eval 对照实验的形状）
def test_empty_and_failure_only_streams_are_safe() -> None:
    empty = compute_metrics([])
    assert empty.as_dict()["failure_repeat_rate"] == 0.0
    assert empty.as_dict()["recovery_rate"] == 0.0
    assert empty.early_stop_count == 0

    # 有失败但没有 agent.observer（未挂观测器的旧数据）→ 分母有值、分子为 0
    failure_only = compute_metrics([_run_started("r1"), _failed("r1", "a1")])
    assert failure_only.runs_with_failure == 1
    assert failure_only.failure_repeat_rate == 0.0
    assert failure_only.recovery_rate == 0.0


# 功能：验证残缺/异构输入被安全忽略（无 run_id、diagnostics 结构不对）
# 设计：分析侧面对的是历史落盘数据，格式不齐是常态；这里确保读指标不会因一条脏数据整体失败
def test_malformed_events_are_ignored() -> None:
    events: list[dict[str, object]] = [
        {"type": "agent.observer", "diagnostics": {"warning": "repeated_failure"}},  # 无 run_id
        {"type": "agent.observer", "run_id": "r1", "diagnostics": "oops"},          # diagnostics 非映射
        {"type": "agent.observer", "run_id": "r1"},                                  # 缺 diagnostics
        {"type": "tool.call_failed"},                                                # 无 run_id
        {"type": "core.started", "listen_addr": "127.0.0.1:7437", "version": "0"},
    ]

    metrics = compute_metrics(events)

    assert metrics == BehaviorMetrics(
        runs=0,
        runs_with_failure=0,
        repeated_failure_runs=0,
        recovery_runs=0,
        early_stop_count=0,
    )


# 功能：验证输出字典恰好包含需求点名的三个指标键
# 设计：键名是下游 Eval 报告的契约，改名=破坏消费方；用精确集合断言把它固定下来
def test_as_dict_exposes_required_metric_names() -> None:
    payload = compute_metrics([]).as_dict()

    assert {"failure_repeat_rate", "recovery_rate", "early_stop_count"} <= set(payload)
    assert isinstance(payload["early_stop_count"], int)


# 功能：验证 render() 提供可用的人读摘要（供分析报告直接粘贴）
# 设计：只断言关键字段出现，不对格式做过度约束，避免测试变成排版校验
def test_render_includes_all_metrics() -> None:
    text = compute_metrics([_run_started("r1"), _failed("r1", "a1")]).render()

    assert "failure_repeat_rate" in text
    assert "recovery_rate" in text
    assert "early_stop_count" in text


# --- 3. 落盘文件入口 ---------------------------------------------------------


# 功能：验证 compute_file_metrics 能直接读 events.jsonl 求指标（Eval 分析侧的主入口）
# 设计：写一份真实 jsonl 到临时目录，覆盖"文件 → load_events → compute_metrics"整条链路，
#       并确认空行不会破坏解析
async def test_compute_file_metrics_reads_events_jsonl(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    lines = [
        _run_started("r1"),
        _failed("r1", "a1"),
        _observer("r1", "repeated_failure"),
        _run_finished("r1", "failed"),
    ]
    path.write_text("\n".join(json.dumps(e) for e in lines) + "\n\n", encoding="utf-8")

    assert len(load_events(path)) == len(lines)
    metrics = compute_file_metrics(path)
    assert metrics.failure_repeat_rate == 1.0
    assert metrics.early_stop_count == 0


# --- 4. 端到端：真实 AgentRunner 产出的产物 → 指标 ----------------------------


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


def _read_call(path: str, uid: str) -> LlmResponse:
    """构造一次 read_file 工具调用响应。"""
    return LlmResponse(
        stop_reason="tool_use",
        tool_calls=[ToolCallBlock(id=uid, name="read_file", input={"path": path})],
    )


# 功能：端到端验证——真实运行时产出的 events.jsonl 能被分析侧算出正确的三个指标
# 设计：复刻 KamaEval worker 接线（真实 AgentRunner + mock provider，不调 LLM），
#       用内置 read_file 读不存在文件稳定制造失败，连失败 3 次后再成功读一次，
#       于是同一个 run 上同时具备"重复失败"与"成功恢复"两个信号。断言两个 rate 均为 1.0、
#       且只读 run 不产生 early_stop——这一次性证明"运行侧产出"与"分析侧消费"是对齐的
async def test_metrics_computed_from_real_runner_artifact(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(invocation, "_RETRY_BASE_S", 0.0)
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "ok.txt").write_text("hello\n", encoding="utf-8")
    monkeypatch.chdir(ws)

    config = KamaConfig()
    config.agent.max_steps = 10
    store = SessionStore(ws / ".eval_sessions")
    bus = EventBus()
    Observer(bus).subscribe()
    runner = AgentRunner(
        config,
        bus=bus,
        provider=_MockProvider(
            [
                _read_call("missing.txt", "t1"),
                _read_call("missing.txt", "t2"),
                _read_call("missing.txt", "t3"),
                _read_call("ok.txt", "t4"),
                LlmResponse(stop_reason="end_turn", text="done"),
            ]
        ),
        permission_manager=None,
    )

    sid = f"sess-{uuid.uuid4().hex[:12]}"
    now = datetime.now(UTC).isoformat()
    session = Session(
        id=sid,
        mode="one_shot",
        status="active",
        title="metrics-e2e",
        created_at=now,
        updated_at=now,
    )
    store.write_meta(session)
    await runner.run_and_capture("goal", run_id="run-0001", session=session, store=store)

    events_path = store.runs_dir(sid) / "run-0001" / "events.jsonl"
    metrics = compute_file_metrics(events_path)

    # 3 次失败调用后重复失败被识别；随后成功读一次构成恢复
    assert metrics.runs == 1
    assert metrics.runs_with_failure == 1
    assert metrics.failure_repeat_rate == 1.0
    assert metrics.recovery_rate == 1.0
    # 全程只读（read_file 不改动任何文件），不应被判为提前结束
    assert metrics.early_stop_count == 0
    # 分母按调用去重：3 次失败调用共 9 条 tool.call_failed，但仍只算 1 个失败 run
    raw = [e["type"] for e in load_events(events_path)]
    assert raw.count("tool.call_failed") == 9
