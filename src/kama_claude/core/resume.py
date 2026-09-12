"""
会话恢复（Context Reset + Handoff Document）。

职责：为中断的会话生成"从磁盘重读状态"的续跑交接文档；daemon 启动时扫描
无 run.finished 的事件流并补记 reason=interrupted 终止标记（对账可查）。
架构位置：位于 Core 核心运行层，供 app.py（启动扫描 + agent.resume 处理器）调用。
主要流程：读 session meta 与最新 run 的事件流 → 提取原目标/计划/笔记/线程尾部 →
渲染成 resume goal（新 run 不回放旧线程，防旧上下文误导，对应设计文档 D2/R4）。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from kama_claude.core.session.store import SessionStore
from kama_claude.core.task.plan_manager import PlanManager

logger = logging.getLogger(__name__)

# 可续跑的 run.finished reason 集合（设计口径：interrupted | cancelled）；
# daemon 启动扫描对无 run.finished 的陈旧事件流补记 interrupted 后同样命中
_RESUMABLE_REASONS = frozenset({"interrupted", "cancelled"})

# 交接文档各段的体量上限：控制 resume goal 的 token 成本，防长线程/长笔记撑爆首步
_NOTES_MAX_CHARS = 4000
_TAIL_MESSAGE_COUNT = 12
_TAIL_MESSAGE_CHARS = 1200


@dataclass
class _RunRecord:
    """从单个 run 的事件流中提取的最小事实集。"""

    run_id: str
    goal: str | None
    status: str | None
    reason: str | None
    steps: int


# 解析单个 run 的 events.jsonl：取 run.started 的 goal 与最后一条 run.finished；
# 损坏行跳过，不抛异常
def _read_run_record(events_path: Path, run_id: str) -> _RunRecord:
    goal: str | None = None
    status: str | None = None
    reason: str | None = None
    steps = 0
    try:
        with events_path.open(encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                event_type = event.get("type")
                if event_type == "run.started":
                    raw_goal = event.get("goal")
                    goal = str(raw_goal) if raw_goal is not None else goal
                elif event_type == "step.started":
                    steps += 1
                elif event_type == "run.finished":
                    status = str(event.get("status", ""))
                    raw_reason = event.get("reason")
                    reason = str(raw_reason) if raw_reason is not None else None
    except OSError:
        logger.warning("cannot read run events path=%s", events_path, exc_info=True)
    return _RunRecord(run_id=run_id, goal=goal, status=status, reason=reason, steps=steps)


# daemon 启动扫描：给每个"有 run.started 却没有 run.finished"的陈旧事件流补记
# 一条 status=failed / reason=interrupted 的终止事件（幂等，重复扫描零追加）；
# 只补标记、不自动续跑——是否恢复由人决定（设计文档 D2）
def scan_and_mark_interrupted_runs(root: Path) -> list[str]:
    marked: list[str] = []
    root = root.expanduser()
    if not root.is_dir():
        return marked
    for events_path in sorted(root.glob("sess-*/runs/*/events.jsonl")):
        run_id = events_path.parent.name
        record = _read_run_record(events_path, run_id)
        if record.goal is None or record.status is not None:
            continue
        marker = {
            "type": "run.finished",
            "run_id": run_id,
            "status": "failed",
            "reason": "interrupted",
            "steps": record.steps,
        }
        try:
            with events_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(marker, ensure_ascii=False) + "\n")
        except OSError:
            logger.warning("cannot mark interrupted run run_id=%s", run_id, exc_info=True)
            continue
        logger.info("marked interrupted run run_id=%s", run_id)
        marked.append(run_id)
    return marked


# 找出 session 中最新一个可续跑的 run：meta.run_ids 从新到旧首个满足
# （无 run.finished）或（reason ∈ interrupted|cancelled）的 run；没有则 None。
# 最后一个 run 已 success 时返回 None——成功会话没有续跑语义
def find_resumable_run(store: SessionStore, sid: str) -> str | None:
    try:
        session = store.read_meta(sid)
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    for run_id in reversed(session.run_ids):
        record = _read_run_record(store.runs_dir(sid) / run_id / "events.jsonl", run_id)
        if record.status is None or record.reason in _RESUMABLE_REASONS:
            return run_id
        if record.status == "success":
            return None
    return None


# 渲染线程尾部：取最后 N 条消息，逐条"role: 文本"并截断，工具块折叠为占位说明
def _render_thread_tail(store: SessionStore, sid: str) -> str:
    try:
        messages = store.read_messages(sid)
    except (OSError, ValueError, json.JSONDecodeError):
        return "(thread unreadable)"
    lines: list[str] = []
    for msg in messages[-_TAIL_MESSAGE_COUNT:]:
        role = str(msg.get("role", "?"))
        content = msg.get("content")
        if isinstance(content, list):
            texts = [
                str(block.get("text", ""))
                for block in content
                if isinstance(block, dict) and block.get("type") == "text"
            ]
            text = " ".join(t for t in texts if t)
        else:
            text = str(content or "")
        text = text.strip()
        if not text:
            continue
        if len(text) > _TAIL_MESSAGE_CHARS:
            text = text[:_TAIL_MESSAGE_CHARS] + "…"
        lines.append(f"[{role}] {text}")
    return "\n\n".join(lines) if lines else "(empty)"


# 生成 Context Reset 续跑 goal（交接文档）：新 run 只带计划/笔记/线程尾部，
# 不回放全量旧消息；无可续跑 run 时返回 None（调用方决定提示或回退）
def build_resume_goal(
    store: SessionStore,
    sid: str,
    *,
    run_id: str | None = None,
) -> str | None:
    try:
        session = store.read_meta(sid)
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    target_run = run_id or find_resumable_run(store, sid)
    if target_run is None:
        return None

    record = _read_run_record(store.runs_dir(sid) / target_run / "events.jsonl", target_run)
    goal = record.goal or session.title or "(unknown goal)"
    reason = record.reason or "interrupted"

    # 计划从上一 run 的 .tasks/plan.json 磁盘状态重读（含已完成项，供模型对照）
    plan_text = ""
    try:
        plan_manager = PlanManager(store.runs_dir(sid) / target_run / ".tasks")
        if plan_manager.get_plan().tasks:
            plan_text = plan_manager.format_list()
    except Exception:  # noqa: BLE001 — 计划缺失/损坏不阻塞 resume，仅留占位
        logger.warning("cannot load plan for resume run_id=%s", target_run, exc_info=True)
    if not plan_text:
        plan_text = "(no plan was created in the previous run)"

    notes = store.read_notes(sid).strip() or "(none)"
    if len(notes) > _NOTES_MAX_CHARS:
        notes = notes[:_NOTES_MAX_CHARS] + "…"

    tail = _render_thread_tail(store, sid)

    return (
        "<resume-handoff>\n"
        f"The previous run of this task was interrupted (reason: {reason}).\n"
        "Continue the task from on-disk state. Do not redo completed work; "
        "re-read any file before editing it (fresh reads are required in a new run).\n"
        "\n"
        "## Original goal\n"
        f"{goal}\n"
        "\n"
        "## Task plan\n"
        f"{plan_text}\n"
        "\n"
        "## Session notes\n"
        f"{notes}\n"
        "\n"
        "## Thread tail (handoff summary, not the full history)\n"
        f"{tail}\n"
        "</resume-handoff>\n"
        "Pick up the task from here: re-read the plan and the current on-disk state "
        "(context reset), then continue with the first incomplete plan item."
    )
