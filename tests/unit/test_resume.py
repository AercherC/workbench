"""
会话恢复（Context Reset + interrupted 扫描）单元测试。

职责：约束 resume 模块的三条不变量——启动扫描只补记无 run.finished 的事件流（幂等）、
可续跑判定只认 interrupted/cancelled、交接文档由磁盘状态（计划/笔记/线程尾部）构成。
架构位置：位于测试层，全部使用临时目录，不触碰真实 ~/.kama 会话。
主要流程：构造 SessionStore + 伪事件流 → 调用扫描/判定/渲染函数 → 断言标记与文档内容。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from kama_claude.core.resume import (
    build_resume_goal,
    find_resumable_run,
    scan_and_mark_interrupted_runs,
)
from kama_claude.core.session.model import Session
from kama_claude.core.session.store import SessionStore
from kama_claude.core.task.plan_manager import PlanManager
from kama_claude.core.task.plan_model import TaskSpec

_SID = "sess-test000001"
_RUN_A = "20260912-000001-aaaaaa"
_RUN_B = "20260912-000002-bbbbbb"


def _now() -> str:
    return datetime.now(UTC).isoformat()


# 构造带两个 run 的会话：run_a 有完整事件流（可指定 status/reason），run_b 可留尾
def _make_store(tmp_path: Path, *, run_a_finished: bool = True) -> SessionStore:
    store = SessionStore(tmp_path)
    session = Session(
        id=_SID, mode="one_shot", status="closed", title="fix the parser",
        created_at=_now(), updated_at=_now(), run_ids=[_RUN_A, _RUN_B],
    )
    store.write_meta(session)

    run_a_events = [
        {"type": "run.started", "run_id": _RUN_A, "goal": "fix the parser bug", "ts": _now()},
        {"type": "step.started", "run_id": _RUN_A, "step": 1, "ts": _now()},
        {"type": "step.finished", "run_id": _RUN_A, "step": 1, "ts": _now()},
    ]
    if run_a_finished:
        run_a_events.append(
            {"type": "run.finished", "run_id": _RUN_A, "status": "success",
             "reason": None, "steps": 1, "ts": _now()},
        )
    _write_events(store, _RUN_A, run_a_events)
    # run_b：默认只有 started 没有 finished（模拟 daemon 被杀）
    _write_events(store, _RUN_B, [
        {"type": "run.started", "run_id": _RUN_B, "goal": "fix the parser bug", "ts": _now()},
        {"type": "step.started", "run_id": _RUN_B, "step": 1, "ts": _now()},
    ])
    return store


# 直接写一个 run 的 events.jsonl（NDJSON）
def _write_events(store: SessionStore, run_id: str, events: list[dict[str, object]]) -> None:
    run_dir = store.runs_dir(_SID) / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    with (run_dir / "events.jsonl").open("w", encoding="utf-8") as f:
        for event in events:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")


# 功能：启动扫描给无 run.finished 的陈旧事件流补记 interrupted 终止标记，且幂等
# 设计：run_a 完整、run_b 缺终止 → 扫描后 run_b 尾部恰好多一条
#       reason=interrupted 的 run.finished；二次扫描零追加（幂等是重启路径的硬要求）
async def test_scan_marks_stale_runs_idempotently(tmp_path: Path) -> None:
    store = _make_store(tmp_path)

    marked = scan_and_mark_interrupted_runs(tmp_path)
    assert marked == [_RUN_B]
    lines = (store.runs_dir(_SID) / _RUN_B / "events.jsonl").read_text(
        encoding="utf-8"
    ).strip().splitlines()
    last = json.loads(lines[-1])
    assert last["type"] == "run.finished"
    assert last["status"] == "failed"
    assert last["reason"] == "interrupted"
    assert last["steps"] == 1

    marked_again = scan_and_mark_interrupted_runs(tmp_path)
    assert marked_again == []


# 功能：扫描对缺失根目录与空目录安全返回空表
# 设计：daemon 首次启动时 sessions 根可能尚不存在，扫描绝不能抛异常拖死启动
async def test_scan_missing_root_is_noop(tmp_path: Path) -> None:
    assert scan_and_mark_interrupted_runs(tmp_path / "nope") == []
    assert scan_and_mark_interrupted_runs(tmp_path) == []


# 功能：可续跑判定——最新 run 无终止（扫描前）或 reason=interrupted/cancelled 命中，
#       最新 run success 时返回 None
# 设计：meta.run_ids 从新到旧逐个检查；success 短路返回 None（成功会话没有续跑语义），
#       failed(runtime_error) 不在设计口径内——既不命中也不短路，继续看更早的 run
async def test_find_resumable_run_by_reason(tmp_path: Path) -> None:
    store = _make_store(tmp_path, run_a_finished=True)
    # 最新 run_b 无终止标记（扫描前形态）→ 可续跑
    assert find_resumable_run(store, _SID) == _RUN_B

    scan_and_mark_interrupted_runs(tmp_path)
    assert find_resumable_run(store, _SID) == _RUN_B

    # 改造 run_b 为 success → 无可续跑
    _write_events(store, _RUN_B, [
        {"type": "run.started", "run_id": _RUN_B, "goal": "g", "ts": _now()},
        {"type": "run.finished", "run_id": _RUN_B, "status": "success",
         "reason": None, "steps": 1, "ts": _now()},
    ])
    assert find_resumable_run(store, _SID) is None

    # 改造 run_b 为 cancelled → 可续跑
    _write_events(store, _RUN_B, [
        {"type": "run.started", "run_id": _RUN_B, "goal": "g", "ts": _now()},
        {"type": "run.finished", "run_id": _RUN_B, "status": "failed",
         "reason": "cancelled", "steps": 1, "ts": _now()},
    ])
    assert find_resumable_run(store, _SID) == _RUN_B


# 功能：无可续跑 run 或 session 缺失时 build_resume_goal 返回 None
# 设计：success 会话与不存在会话都不该产出交接文档——调用方据此提示而非误启动新 run
async def test_build_resume_goal_returns_none_when_not_resumable(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    _write_events(store, _RUN_B, [
        {"type": "run.started", "run_id": _RUN_B, "goal": "g", "ts": _now()},
        {"type": "run.finished", "run_id": _RUN_B, "status": "success",
         "reason": None, "steps": 1, "ts": _now()},
    ])
    assert build_resume_goal(store, _SID) is None
    assert build_resume_goal(store, "sess-missing00001") is None


# 功能：交接文档由磁盘状态构成——原目标、计划清单、笔记、线程尾部齐全，不含全量历史
# 设计：造一个带计划/笔记/线程的中断会话，断言 goal 含四段内容与 resume-handoff 包裹；
#       线程尾部只保留最后若干条（Context Reset 口径），且提示重读文件后再编辑
async def test_build_resume_goal_contains_handoff_sections(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    # 上一 run 的计划：一项完成一项待办
    plan = PlanManager(store.runs_dir(_SID) / _RUN_B / ".tasks")
    await plan.create_plan([
        TaskSpec(subject="write failing test", completion_criteria="test exists"),
        TaskSpec(subject="fix parser", completion_criteria="tests pass"),
    ])
    await plan.update_task(1, status="completed")
    # 会话笔记与线程历史
    store.append_note(_SID, "parser bug is in lexer.py line 42", _RUN_A)
    store.append_message(_SID, "user", "please fix the parser bug", run_id=_RUN_A)
    store.append_message(_SID, "assistant", "I found the root cause and started fixing", run_id=_RUN_A)
    for i in range(11):
        store.append_message(_SID, "user", f"filler message {i}", run_id=_RUN_A)

    goal = build_resume_goal(store, _SID)
    assert goal is not None
    assert "<resume-handoff>" in goal
    assert "fix the parser bug" in goal          # 原目标
    assert "[x] #1: write failing test" in goal  # 计划（含已完成项）
    assert "[ ] #2: fix parser" in goal          # 待办项
    assert "lexer.py line 42" in goal            # 笔记
    assert "root cause" in goal                  # 线程尾部（assistant 消息）
    assert "filler message 10" in goal           # 尾部含最近消息
    assert "please fix" not in goal              # 超出尾窗的最早消息不回放（Context Reset）
    assert "re-read" in goal                     # 新 run 必须先重读再编辑
