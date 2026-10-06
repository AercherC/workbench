"""
Trace 归一化层（双维度评测 Phase A）。

职责：把 run 的 events.jsonl（运行时原始事实流）归一化为统一 schema 的 trace.jsonl，
使所有 Agent 行为可回放、可分析。
架构位置：位于 Eval Trace 层，被 recorder / trace_analyzer 消费；纯离线，不运行 Agent。

设计约束：
- 事件映射只做「改名与结构对齐」，不推断、不丢弃事实；无法归一化的事件按原 type 透传；
- test.started / test.finished 是补充视角：对判定为 VERIFYING 的 bash 调用额外派生一条
  验证事件（复用 core.actions.semantics.profile_action 的唯一验证语义），tool.* 记录仍然保留；
- llm.request 由 step.started 派生（一次 step = 一次 LLM 请求，AgentLoop 语义等价），
  llm.response 由 llm.usage 派生（携带 token 用量）；
- duration_ms 优先取源事件的 elapsed_ms，缺失时由 ts 差值回填。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from kama_claude.core.actions.semantics import profile_action
from kama_claude.core.events.activity import classify_tool

# 归一化事件类型集合（新增事件类型无需在此登记，透传即可）
TRACE_TOOL_EVENTS = ("tool.called", "tool.finished", "tool.failed")
TRACE_PLAN_EVENTS = ("plan.created", "plan.updated", "task.started", "task.completed")


class TraceRecord(BaseModel):
    """统一 trace 事件记录（方案 §5 的字段 + extra 透传源事件关键字段）。"""

    id: int
    timestamp: str
    run_id: str
    type: str
    task_id: int | None = None
    action: str | None = None  # 工具语义类别（planning/exploring/executing/verifying）
    tool: str | None = None
    success: bool | None = None
    duration_ms: int | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


def _iso_diff_ms(start: str | None, end: str | None) -> int | None:
    """两个 ISO 时间戳的毫秒差；任一缺失或解析失败返回 None。"""
    if not start or not end:
        return None
    try:
        delta = datetime.fromisoformat(end) - datetime.fromisoformat(start)
        return max(0, int(delta.total_seconds() * 1000))
    except ValueError:
        return None


def _record(seq: int, ev: dict[str, Any], **fields: Any) -> TraceRecord:
    fields.setdefault("timestamp", str(ev.get("ts", "")))
    fields.setdefault("run_id", str(ev.get("run_id", "")))
    return TraceRecord(id=seq, type=str(fields.pop("type", ev.get("type", ""))), **fields)


def _source_payload(ev: dict[str, Any]) -> dict[str, Any]:
    """返回未被统一顶层字段消费的源事件 payload，保证未知事件无损透传。"""
    return {key: value for key, value in ev.items() if key not in {"type", "ts", "run_id"}}


def normalize_events(events: list[dict[str, Any]]) -> list[TraceRecord]:
    """把一次 run 的原始事件流归一化为统一 trace 记录。

    顺序保持源事件顺序；id 按序号分配（trace 内单调递增）。
    """
    records: list[TraceRecord] = []
    # tool_use_id → (tool.called 的时间戳, params)；用于 duration 回填与 finished 侧语义分类
    started_info: dict[str, tuple[str, dict[str, Any]]] = {}
    seq = 0

    for ev in events:
        etype = ev.get("type", "")

        if etype == "run.started":
            records.append(
                _record(seq, ev, type="agent.started", extra={"goal": ev.get("goal", "")})
            )
        elif etype == "run.finished":
            status = ev.get("status", "")
            records.append(
                _record(
                    seq,
                    ev,
                    type="agent.finished",
                    success=status == "success",
                    extra={"status": status, "reason": ev.get("reason"), "steps": ev.get("steps")},
                )
            )
        elif etype == "step.started":
            records.append(_record(seq, ev, type="llm.request", extra={"step": ev.get("step")}))
        elif etype == "step.finished":
            records.append(_record(seq, ev, type="step.finished", extra={"step": ev.get("step")}))
        elif etype == "tool.call_started":
            uid = str(ev.get("tool_use_id", ""))
            started_info[uid] = (str(ev.get("ts", "")), dict(ev.get("params", {})))
            tool = str(ev.get("tool_name", ""))
            params = ev.get("params", {})
            semantics = profile_action(tool, params)
            kind = classify_tool(tool, params)
            records.append(
                _record(
                    seq,
                    ev,
                    type="tool.called",
                    tool=tool,
                    action=kind.value,
                    extra={"tool_use_id": uid, "params_keys": sorted(ev.get("params", {}).keys())},
                )
            )
            # 验证语义由 canonical profile_action 判定；UI 阶段仍沿用既有 action 值。
            if semantics.is_verification:
                records[-1].action = "verifying"
                seq += 1
                records.append(
                    _record(
                        seq,
                        ev,
                        type="test.started",
                        tool=tool,
                        action="verifying",
                        extra={"tool_use_id": uid},
                    )
                )
        elif etype == "tool.call_finished":
            tool = str(ev.get("tool_name", ""))
            uid = str(ev.get("tool_use_id", ""))
            start_ts, params = started_info.get(uid, ("", {}))
            duration = ev.get("elapsed_ms")
            if duration is None:
                duration = _iso_diff_ms(start_ts, ev.get("ts"))
            records.append(
                _record(
                    seq,
                    ev,
                    type="tool.finished",
                    tool=tool,
                    success=True,
                    duration_ms=int(duration) if duration is not None else None,
                    extra={
                        "tool_use_id": uid,
                        "workspace_changes": ev.get("workspace_changes"),
                    },
                )
            )
            if profile_action(tool, params).is_verification:
                seq += 1
                records.append(
                    _record(
                        seq,
                        ev,
                        type="test.finished",
                        tool=tool,
                        success=True,
                        duration_ms=int(duration) if duration is not None else None,
                        extra={"tool_use_id": uid, "exit_code": ev.get("exit_code")},
                    )
                )
        elif etype == "tool.call_failed":
            uid = str(ev.get("tool_use_id", ""))
            tool = str(ev.get("tool_name", ""))
            start_ts, params = started_info.get(uid, ("", {}))
            duration = ev.get("elapsed_ms")
            if duration is None:
                duration = _iso_diff_ms(start_ts, ev.get("ts"))
            records.append(
                _record(
                    seq,
                    ev,
                    type="tool.failed",
                    tool=tool,
                    success=False,
                    duration_ms=int(duration) if duration is not None else None,
                    extra={
                        "tool_use_id": uid,
                        "error_class": ev.get("error_class"),
                        "error_message": ev.get("error_message"),
                        "exit_code": ev.get("exit_code"),
                        "workspace_changes": ev.get("workspace_changes"),
                    },
                )
            )
            # 只有进程型验证命令提供非零退出码时，才能确定“测试已执行但失败”。
            # timeout/权限/异常等 tool failure 不派生 test.finished，避免混淆事实层。
            exit_code = ev.get("exit_code")
            if (
                profile_action(tool, params).is_verification
                and isinstance(exit_code, int)
                and exit_code != 0
            ):
                seq += 1
                records.append(
                    _record(
                        seq,
                        ev,
                        type="test.finished",
                        tool=tool,
                        success=False,
                        duration_ms=int(duration) if duration is not None else None,
                        extra={"tool_use_id": uid, "exit_code": exit_code},
                    )
                )
        elif etype in ("plan.created", "plan.updated"):
            records.append(
                _record(
                    seq,
                    ev,
                    type=etype,
                    extra={"version": ev.get("version"), "task_count": ev.get("task_count")},
                )
            )
        elif etype in ("task.started", "task.completed"):
            task_id = ev.get("task_id")
            records.append(
                _record(
                    seq,
                    ev,
                    type=etype,
                    task_id=int(task_id) if task_id is not None else None,
                    extra={"subject": ev.get("subject", "")},
                )
            )
        elif etype == "llm.usage":
            records.append(
                _record(
                    seq,
                    ev,
                    type="llm.response",
                    extra={
                        "input_tokens": ev.get("input_tokens", 0),
                        "output_tokens": ev.get("output_tokens", 0),
                        "context_pct": ev.get("context_pct", 0.0),
                    },
                )
            )
        else:
            # permission.* / subagent.* / context.compacted / log.line 等：透传保留事实
            records.append(_record(seq, ev, type=etype, extra=_source_payload(ev)))

        seq += 1
    return records


def load_events_jsonl(path: str) -> list[dict[str, Any]]:
    """读取 events.jsonl 为事件 dict 列表；坏行跳过（与 graders.base.load_events 语义一致）。"""
    out: list[dict[str, Any]] = []
    try:
        text = open(path, encoding="utf-8").read()  # noqa: SIM115
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def write_trace_jsonl(records: list[TraceRecord], path: str) -> None:
    """把 trace 记录写为 jsonl（逐行 model_dump_json）。"""
    with open(path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(r.model_dump_json() + "\n")


def build_trace_file(events_path: str, trace_path: str) -> list[TraceRecord]:
    """events.jsonl → trace.jsonl 一步完成，返回记录（供分析器复用）。"""
    records = normalize_events(load_events_jsonl(events_path))
    write_trace_jsonl(records, trace_path)
    return records
