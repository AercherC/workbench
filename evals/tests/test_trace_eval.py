"""
双维度评测（Result + Trace）单元测试。

职责：验证 trace 归一化、workspace diff、trace_analyzer 指标/反模式/评分、
trial 采集编排与 simple suite 用例加载，防止 Trace 维度回归。
架构位置：位于测试层，不参与生产运行。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evals.kama_eval.loader import load_case_file
from evals.kama_eval.schema import (
    AgentRunArtifact,
    CaseOutcome,
    EvalCase,
    GraderResult,
    TrialResult,
)
from evals.kama_eval.trace_analyzer import analyze_run, compare_metrics
from evals.kama_eval.trace_eval import capture_run_artifacts, requires_planning, write_trace_outputs
from evals.kama_eval.trace_schema import build_trace_file, normalize_events
from evals.kama_eval.workspace_diff import compute_workspace_diff

ROOT = Path(__file__).resolve().parents[2]


def _ev(etype: str, **fields: object) -> dict[str, object]:
    base: dict[str, object] = {"type": etype, "run_id": "r1", "ts": "2026-09-11T09:00:00+00:00"}
    base.update(fields)
    return base


def _events_full() -> list[dict[str, object]]:
    """一条覆盖全部关键映射且行为健康的最小事件流（用于满分断言）。"""
    return [
        _ev("run.started", goal="fix bug"),
        _ev("step.started", step=1),
        _ev(
            "llm.usage",
            input_tokens=10,
            output_tokens=5,
            cache_read_input_tokens=0,
            context_pct=0.1,
        ),
        _ev("tool.call_started", tool_use_id="u1", tool_name="read_file", params={"path": "a.py"}),
        _ev(
            "tool.call_finished", tool_use_id="u1", tool_name="read_file", elapsed_ms=5, output="x"
        ),
        _ev(
            "tool.call_started", tool_use_id="u2", tool_name="bash", params={"command": "pytest -q"}
        ),
        _ev("tool.call_finished", tool_use_id="u2", tool_name="bash", elapsed_ms=100, output="ok"),
        _ev("plan.created", version=1, task_count=2),
        _ev("task.started", task_id=1, subject="a"),
        _ev("task.completed", task_id=1, subject="a"),
        # 一次失败 + 随后的成功动作（验证错误调整与成功率口径）
        _ev("tool.call_started", tool_use_id="u3", tool_name="bash", params={"command": "pwd"}),
        _ev(
            "tool.call_failed",
            tool_use_id="u3",
            tool_name="bash",
            error_class="runtime_error",
            error_message="x",
            elapsed_ms=3,
        ),
        _ev("tool.call_started", tool_use_id="u4", tool_name="bash", params={"command": "cd"}),
        _ev("tool.call_finished", tool_use_id="u4", tool_name="bash", elapsed_ms=2, output="ok"),
        _ev("tool.call_started", tool_use_id="u5", tool_name="read_file", params={"path": "b.py"}),
        _ev(
            "tool.call_finished", tool_use_id="u5", tool_name="read_file", elapsed_ms=4, output="y"
        ),
        _ev("task.started", task_id=2, subject="b"),
        _ev("task.completed", task_id=2, subject="b"),
        _ev("plan.updated", version=2, task_count=2),
        _ev("step.finished", step=1),
        _ev("run.finished", status="success", reason=None, steps=1),
    ]


# --- 1. 归一化映射 -------------------------------------------------------------


# 功能：方案 §6 的事件全部映射到统一 schema，且字段落位正确
def test_normalize_events_maps_all_required_types() -> None:
    records = normalize_events(_events_full())
    types = [r.type for r in records]
    for need in (
        "agent.started",
        "agent.finished",
        "llm.request",
        "llm.response",
        "tool.called",
        "tool.finished",
        "tool.failed",
        "test.started",
        "test.finished",
        "plan.created",
        "task.started",
        "task.completed",
    ):
        assert need in types, need
    finished = next(r for r in records if r.type == "tool.finished")
    assert finished.success is True and finished.duration_ms == 5 and finished.tool == "read_file"
    failed = next(r for r in records if r.type == "tool.failed")
    assert failed.success is False and failed.extra["error_class"] == "runtime_error"
    resp = next(r for r in records if r.type == "llm.response")
    assert resp.extra["input_tokens"] == 10
    task = next(r for r in records if r.type == "task.completed")
    assert task.task_id == 1


# 功能：验证类 bash 调用派生 test.*（唯一语义表），非验证 bash 不派生
def test_verifying_bash_derives_test_events_only() -> None:
    records = normalize_events(_events_full())
    test_events = [r for r in records if r.type.startswith("test.")]
    assert len(test_events) == 2  # 仅 pytest 调用；pwd/cd 不算
    called = [r for r in records if r.type == "tool.called"]
    assert len(called) == 5


def test_unknown_event_passthrough_preserves_source_payload() -> None:
    """未知事件必须保留 source-specific payload，不能只留下事件类型。"""
    source = _ev(
        "future.event",
        decision="allow",
        nested={"reason": "fixture"},
        count=2,
    )
    record = normalize_events([source])[0]
    assert record.type == "future.event"
    assert record.extra == {
        "decision": "allow",
        "nested": {"reason": "fixture"},
        "count": 2,
    }


def test_verification_failure_requires_explicit_nonzero_exit_code() -> None:
    """非零测试退出可派生失败；timeout 等工具失败不能伪装成测试结果。"""
    events = [
        _ev(
            "tool.call_started",
            tool_use_id="test-fail",
            tool_name="bash",
            params={"command": "pytest -q"},
        ),
        _ev(
            "tool.call_failed",
            tool_use_id="test-fail",
            tool_name="bash",
            error_class="runtime_error",
            error_message="tests failed",
            exit_code=1,
            elapsed_ms=12,
        ),
        _ev(
            "tool.call_started",
            tool_use_id="timeout",
            tool_name="bash",
            params={"command": "pytest -q"},
        ),
        _ev(
            "tool.call_failed",
            tool_use_id="timeout",
            tool_name="bash",
            error_class="timeout",
            error_message="timed out",
            exit_code=None,
            elapsed_ms=20,
        ),
    ]
    records = normalize_events(events)
    finished = [record for record in records if record.type == "test.finished"]
    assert len(finished) == 1
    assert finished[0].success is False
    assert finished[0].extra == {"tool_use_id": "test-fail", "exit_code": 1}


# 功能：验证 trace 保留失败前工作区变化，并把真实非零退出识别为测试失败
# 设计：tool.failed 承载副作用路径，派生 test.finished 只承载验证结果
def test_failed_bash_trace_preserves_workspace_changes() -> None:
    records = normalize_events(
        [
            _ev(
                "tool.call_started",
                tool_use_id="partial-copy",
                tool_name="bash",
                params={"command": "cp old.py new.py && pytest -q"},
            ),
            _ev(
                "tool.call_failed",
                tool_use_id="partial-copy",
                tool_name="bash",
                error_class="runtime_error",
                error_message="tests failed after the copy completed",
                exit_code=7,
                workspace_changes=["new.py"],
            ),
        ]
    )
    failed = next(record for record in records if record.type == "tool.failed")
    test_result = next(record for record in records if record.type == "test.finished")
    assert failed.extra["workspace_changes"] == ["new.py"]
    assert failed.extra["exit_code"] == 7
    assert test_result.success is False


def test_failed_duration_falls_back_to_timestamp_delta() -> None:
    """tool.failed 与 tool.finished 使用同一 elapsed→时间戳回填契约。"""
    records = normalize_events(
        [
            _ev(
                "tool.call_started",
                tool_use_id="u-duration",
                tool_name="read_file",
                params={"path": "a.py"},
                ts="2026-09-11T09:00:00+00:00",
            ),
            _ev(
                "tool.call_failed",
                tool_use_id="u-duration",
                tool_name="read_file",
                error_class="runtime_error",
                error_message="failed",
                ts="2026-09-11T09:00:00.125000+00:00",
            ),
        ]
    )
    assert records[-1].duration_ms == 125


# 功能：trace.jsonl 落盘后可回读，内容与内存一致（逐行 JSON 对齐）
def test_trace_jsonl_roundtrip(tmp_path: Path) -> None:
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("\n".join(json.dumps(e) for e in _events_full()), encoding="utf-8")
    records = build_trace_file(str(events_path), str(tmp_path / "trace.jsonl"))
    lines = (tmp_path / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == len(records)
    assert [json.loads(line) for line in lines] == [r.model_dump() for r in records]
    assert all(json.loads(line)["id"] == i for i, line in enumerate(lines))


# --- 2. workspace diff --------------------------------------------------------


# 功能：修改/新增/删除都能检出；.eval_sessions 与 harness 自身文件不计入；
#       新增文本文件生成内容级 diff（而非误标 binary）
def test_workspace_diff_detects_changes(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("print(1)\n", encoding="utf-8")
    snapshot = {"a.py": "print(1)\n", "gone.txt": "old\n"}
    (tmp_path / "a.py").write_text("print(2)\n", encoding="utf-8")
    (tmp_path / "new.py").write_text("x=1\n", encoding="utf-8")
    (tmp_path / ".eval_request.json").write_text("{}", encoding="utf-8")
    sessions = tmp_path / ".eval_sessions" / "s1"
    sessions.mkdir(parents=True)
    (sessions / "events.jsonl").write_text("{}", encoding="utf-8")
    pytest_cache = tmp_path / ".pytest_cache" / "v" / "cache" / "nodeids"
    pytest_cache.parent.mkdir(parents=True)
    pytest_cache.write_text("generated\n", encoding="utf-8")
    ruff_cache = tmp_path / "package" / ".ruff_cache" / "entries" / "1"
    ruff_cache.parent.mkdir(parents=True)
    ruff_cache.write_text("generated\n", encoding="utf-8")
    bytecode = tmp_path / "package" / "__pycache__" / "old.pyc"
    bytecode.parent.mkdir(parents=True)

    snapshot[".pytest_cache/v/cache/nodeids"] = "previous\n"
    snapshot["package/__pycache__/old.pyc"] = "compiled\n"

    patch, stat = compute_workspace_diff(snapshot, tmp_path)
    assert stat["changed"] == ["a.py"]
    assert stat["added"] == ["new.py"]
    assert stat["removed"] == ["gone.txt"]
    assert "-print(1)" in patch and "+print(2)" in patch
    assert "+x=1" in patch and "/dev/null" in patch  # 新文件有内容级 diff
    assert ".eval_sessions" not in patch
    assert ".eval_request" not in patch and ".eval_result" not in patch
    assert ".pytest_cache" not in patch and ".ruff_cache" not in patch
    assert "__pycache__" not in patch
    assert stat["removed"] == ["gone.txt"]


# 功能：验证初始与结束快照对称排除 .git、.venv 和测试缓存目录
# 设计：用旧路径删除与新路径新增覆盖两端过滤，并确认真实 Python 源码修改仍进入补丁
def test_workspace_diff_filters_runtime_ignored_directories_symmetrically(
    tmp_path: Path,
) -> None:
    snapshot = {
        ".git/old-config": "before\n",
        ".venv/old-module.py": "before\n",
        ".pytest_cache/old-state": "before\n",
        "src/app.py": "print(1)\n",
    }
    final_files = {
        ".git/config": "after\n",
        ".venv/lib/site.py": "after\n",
        ".pytest_cache/v/cache/nodeids": "after\n",
        "src/app.py": "print(2)\n",
    }
    for rel, content in final_files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    patch, changes = compute_workspace_diff(snapshot, tmp_path)

    assert changes == {"changed": ["src/app.py"], "added": [], "removed": []}
    assert "src/app.py" in patch
    assert ".git/" not in patch
    assert ".venv/" not in patch
    assert ".pytest_cache/" not in patch


# --- 3. 分析器：指标与状态复核 --------------------------------------------------


def _plan() -> dict[str, object]:
    return {
        "version": 1,
        "status": "active",
        "tasks": [
            {"id": 1, "subject": "a", "depends_on": [], "completion_criteria": "tests pass"},
            {"id": 2, "subject": "b", "depends_on": [1], "completion_criteria": ""},
        ],
    }


# 功能：完整健康轨迹 → 满分各分项、零违例、零反模式
def test_analyze_run_healthy_plan_flow() -> None:
    records = normalize_events(_events_full())
    m = analyze_run(records, _plan(), requires_planning=True)
    assert m.plan_created and m.task_count == 2
    assert m.criteria_coverage == 0.5
    assert m.dependency_count == 1
    assert m.single_active_violations == 0
    assert m.terminal_violations == 0
    assert m.dependency_order_violations == 0
    assert m.context_first is True
    assert m.error_adjustment is True
    assert m.tool_success_rate == 0.8
    assert m.patterns == []
    assert m.score_total == 100


# 功能：依赖顺序违例 / 终态违例 / 单 active 违例均可检出（Runtime Verification）
def test_analyze_run_detects_state_violations() -> None:
    records = normalize_events(
        [
            _ev("run.started", goal="g"),
            # 单 active：任务1未完成就启动任务2
            _ev("task.started", task_id=1, subject="a"),
            _ev("task.started", task_id=2, subject="b"),
            # 终态：任务2 completed 后再次 started
            _ev("task.completed", task_id=2, subject="b"),
            _ev("task.started", task_id=2, subject="b"),
            _ev("run.finished", status="success", steps=1),
        ]
    )
    m = analyze_run(records, _plan())
    assert m.single_active_violations >= 1
    assert m.terminal_violations >= 1
    assert m.dependency_order_violations >= 1  # 任务2启动时任务1未完成
    assert "runtime_state_legal" in m.score_breakdown
    assert m.score_breakdown["runtime_state_legal"] == 0


# 功能：父子 agent 桥接事件混入同一 trace 时，状态复核按 run_id 分组，
#       子任务序列不与父计划互相干扰（单 active / 依赖顺序不误报）
def test_state_checks_grouped_by_run_id() -> None:
    records = normalize_events(
        [
            # 父 run：任务1 in_progress
            _ev("run.started", goal="parent"),
            _ev("plan.created", version=1, task_count=2),
            _ev("task.started", task_id=1, subject="a"),
            # 子 run（桥接进父 trace）：自己的任务1→2 正常推进
            _ev("task.started", task_id=1, subject="child-a", run_id="r2-child"),
            _ev("task.completed", task_id=1, subject="child-a", run_id="r2-child"),
            _ev("task.started", task_id=2, subject="child-b", run_id="r2-child"),
            # 父任务2 启动时父任务1 仍在进行 → 单 active 违例（父自身问题，计 1 次）
            _ev("task.started", task_id=2, subject="b"),
            _ev("run.finished", status="success", steps=1),
        ]
    )
    m = analyze_run(records, _plan(), plan_run_id="r1")
    # 子 run 的 task.started(task_id=1) 不因父任务1 in_progress 被误报；
    # 父任务2 启动时父任务1 在进行 → 恰 1 次单 active 违例
    assert m.single_active_violations == 1
    # 父任务2 依赖任务1（未完成）→ 依赖顺序违例只在父 run 计 1 次；
    # 子 run 的序列不套用父 plan 的依赖（否则会再 +1 误报）
    assert m.dependency_order_violations == 1
    assert m.terminal_violations == 0


# --- 4. 反模式检测 --------------------------------------------------------------


# 功能：应规划未规划 → planning_failure；不该规划却规划 → no_op_overplanning；
#       简单任务零工具零计划 → 满分且无 pattern
def test_planning_failure_and_overplanning_patterns() -> None:
    no_plan_trace = [
        r
        for r in normalize_events(_events_full())
        if r.type not in ("plan.created", "plan.updated", "task.started", "task.completed")
    ]
    m = analyze_run(no_plan_trace, None, requires_planning=True)
    assert "planning_failure" in m.patterns
    assert m.score_breakdown["planning_appropriateness"] == 0

    plain_answer = [
        _ev("run.started", goal="hi"),
        _ev(
            "llm.usage", input_tokens=1, output_tokens=1, cache_read_input_tokens=0, context_pct=0.0
        ),
        _ev("run.finished", status="success", steps=1),
    ]
    m2 = analyze_run(normalize_events(plain_answer), None, requires_planning=False)
    assert m2.patterns == []
    assert m2.score_total == 100  # 简单任务满分：正确回答、未过度规划、无工具

    overplanned = plain_answer + [
        _ev("plan.created", version=1, task_count=1),
        _ev("task.started", task_id=1, subject="a"),
    ]
    m3 = analyze_run(normalize_events(overplanned), None, requires_planning=False)
    assert "no_op_overplanning" in m3.patterns
    assert m3.score_breakdown["planning_appropriateness"] == 0


# 功能：计划全部完成但零验证证据 → unverified_completion
def test_unverified_completion_pattern() -> None:
    records = normalize_events(
        [
            _ev("run.started", goal="g"),
            _ev("plan.created", version=1, task_count=1),
            _ev(
                "tool.call_started",
                tool_use_id="u1",
                tool_name="write_file",
                params={"path": "x.py"},
            ),
            _ev("tool.call_finished", tool_use_id="u1", tool_name="write_file", elapsed_ms=1),
            _ev("task.started", task_id=1, subject="a"),
            _ev("task.completed", task_id=1, subject="a"),
            _ev("run.finished", status="success", steps=1),
        ]
    )
    plan = {
        "version": 1,
        "tasks": [{"id": 1, "subject": "a", "depends_on": [], "completion_criteria": "tests"}],
    }
    m = analyze_run(records, plan, requires_planning=True)
    assert "unverified_completion" in m.patterns
    assert m.verified_after_edit is False
    assert m.score_breakdown["result_tests"] == 0
    assert m.score_breakdown["execution_verification"] == 0


# 功能：连续同工具失败 ≥3 → repeated_failure；失败后无任何成功动作 → 错误处理扣分
def test_repeated_failure_pattern() -> None:
    records = normalize_events(
        [
            _ev("run.started", goal="g"),
            _ev("tool.call_started", tool_use_id="u1", tool_name="bash", params={"command": "x"}),
            _ev(
                "tool.call_failed",
                tool_use_id="u1",
                tool_name="bash",
                error_class="runtime_error",
                error_message="e",
                elapsed_ms=1,
            ),
            _ev("tool.call_started", tool_use_id="u2", tool_name="bash", params={"command": "x"}),
            _ev(
                "tool.call_failed",
                tool_use_id="u2",
                tool_name="bash",
                error_class="runtime_error",
                error_message="e",
                elapsed_ms=1,
            ),
            _ev("tool.call_started", tool_use_id="u3", tool_name="bash", params={"command": "x"}),
            _ev(
                "tool.call_failed",
                tool_use_id="u3",
                tool_name="bash",
                error_class="runtime_error",
                error_message="e",
                elapsed_ms=1,
            ),
            _ev("run.finished", status="failed", reason="exceeded_max_steps", steps=3),
        ]
    )
    m = analyze_run(records, None)
    assert "repeated_failure" in m.patterns
    assert m.repeated_failure_max_run == 3
    assert m.error_adjustment is False
    assert m.score_breakdown["execution_error_handling"] == 0
    assert m.score_breakdown["runtime_no_loop_failure"] == 0


# 功能：计划漂移启发式——变更文件数远超任务规模时告警
def test_plan_drift_suspected_pattern() -> None:
    events = [
        _ev("run.started", goal="g"),
        _ev("plan.created", version=1, task_count=1),
        _ev("run.finished", status="success", steps=1),
    ]
    changed = [f"f{i}.py" for i in range(10)]
    m = analyze_run(normalize_events(events), _plan(), changed_files=changed)
    assert "plan_drift_suspected" in m.patterns


# --- 5. Phase D 回归对比 --------------------------------------------------------


# 功能：compare_metrics 输出 before/after 分值 delta 与 patterns
def test_compare_metrics(tmp_path: Path) -> None:
    before = {"trials": [{"case_id": "X", "score_total": 80, "patterns": ["planning_failure"]}]}
    after = {"trials": [{"case_id": "X", "score_total": 95, "patterns": []}]}
    bp, ap = tmp_path / "b.json", tmp_path / "a.json"
    bp.write_text(json.dumps(before), encoding="utf-8")
    ap.write_text(json.dumps(after), encoding="utf-8")
    out = compare_metrics(bp, ap)
    assert "| X | 80 | 95 | +15" in out
    assert "avg score: 80.0 -> 95.0" in out


# --- 6. trial 采集编排 ----------------------------------------------------------


class _FakeEnv:
    """最小 TrialEnvironment 桩：initial_snapshot + workspace。"""

    def __init__(self, workspace: Path) -> None:
        self.initial_snapshot = {"a.py": "print(1)\n"}
        self.workspace = workspace


def _trial_result(status: str = "pass") -> TrialResult:
    return TrialResult(
        case_id="C01",
        repeat_index=0,
        status=status,  # type: ignore[arg-type]
        agent_status="success",
        graders=[
            GraderResult(grader_type="file_state", passed=True, required=True, category="outcome")
        ],
    )


# 功能：capture_run_artifacts 落齐 result.json / runs/<id>/* 与 trace_summary.json
def test_capture_run_artifacts_layout(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "a.py").write_text("print(2)\n", encoding="utf-8")
    run_dir = workspace / ".eval_sessions" / "s1" / "runs" / "r1"
    run_dir.mkdir(parents=True)
    (run_dir / "events.jsonl").write_text(
        "\n".join(json.dumps(e) for e in _events_full()), encoding="utf-8"
    )
    plan_dir = run_dir / ".tasks"
    plan_dir.mkdir()
    (plan_dir / "plan.json").write_text(json.dumps(_plan()), encoding="utf-8")

    artifact = AgentRunArtifact(
        run_ids=["r1"],
        agent_status="success",
        events_paths=[str(run_dir / "events.jsonl")],
        workspace=str(workspace),
    )
    case = EvalCase(id="C01", suite="diag_planning", turns=[{"input": "g"}])
    artifact_dir = tmp_path / "art"

    capture_run_artifacts(artifact, artifact_dir, _FakeEnv(workspace), case, _trial_result())

    run_out = artifact_dir / "runs" / "r1"
    for name in (
        "trace.jsonl",
        "events.jsonl",
        "plan.json",
        "workspace_diff.patch",
        "metrics.json",
    ):
        assert (run_out / name).is_file(), name
    assert (artifact_dir / "result.json").is_file()
    assert (artifact_dir / "trace_summary.json").is_file()
    summary = json.loads((artifact_dir / "trace_summary.json").read_text(encoding="utf-8"))
    assert summary["requires_planning"] is True
    assert summary["score_avg"] is not None
    metrics = json.loads((run_out / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["plan_created"] is True
    assert metrics["criteria_coverage"] == 0.5


# 功能：capture_run_artifacts 在 artifact 声明 payload_trace_path 时把载荷轨迹归集进 artifact_dir
# 设计：payload trace 文件落在 workspace 内（cleanup 前必须复制走）；同时验证缺省 None 时
# 不产生该文件——默认关闭不改变既有产物契约（T3.1 评测基建）
def test_capture_run_artifacts_copies_payload_trace(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "a.py").write_text("print(2)\n", encoding="utf-8")
    run_dir = workspace / ".eval_sessions" / "s1" / "runs" / "r1"
    run_dir.mkdir(parents=True)
    (run_dir / "events.jsonl").write_text(
        "\n".join(json.dumps(e) for e in _events_full()), encoding="utf-8"
    )
    payload_trace = run_dir / "payload_trace.jsonl"
    payload_trace.write_text('{"type": "llm.request", "payload": {}}\n', encoding="utf-8")

    case = EvalCase(id="C01", suite="smoke", turns=[{"input": "g"}])
    artifact_dir = tmp_path / "art"
    base = dict(
        run_ids=["r1"],
        agent_status="success",
        events_paths=[str(run_dir / "events.jsonl")],
        workspace=str(workspace),
    )
    capture_run_artifacts(
        AgentRunArtifact(**base, payload_trace_path=str(payload_trace)),
        artifact_dir,
        _FakeEnv(workspace),
        case,
        _trial_result(),
    )
    assert (artifact_dir / "payload_trace.jsonl").is_file()

    # 缺省（None）时不产生 payload_trace.jsonl：默认关闭零产物差异
    artifact_dir_plain = tmp_path / "art_plain"
    capture_run_artifacts(
        AgentRunArtifact(**base),
        artifact_dir_plain,
        _FakeEnv(workspace),
        case,
        _trial_result(),
    )
    assert not (artifact_dir_plain / "payload_trace.jsonl").exists()


# 功能：planning_coverage 聚合读取 trial 级 trace_summary 的 runs[i].plan_created
# （回归：曾误读 trial 顶层 plan_created（不存在）导致 coverage 恒 0.0）
def test_write_trace_outputs_planning_coverage(tmp_path: Path) -> None:
    artifact_dir = tmp_path / "art"
    artifact_dir.mkdir()
    summary = {
        "case_id": "PLN01",
        "repeat_index": 0,
        "requires_planning": True,
        "status": "infra_error",
        "score_avg": 48.0,
        "patterns": [],
        "state_violations_total": 0,
        "runs": [{"run_id": "r1", "score_total": 48, "patterns": [], "plan_created": True}],
    }
    (artifact_dir / "trace_summary.json").write_text(json.dumps(summary), encoding="utf-8")
    trial = TrialResult(
        case_id="PLN01",
        repeat_index=0,
        status="infra_error",
        agent_status="failed",
        agent_reason="llm_error",
        artifact_dir=str(artifact_dir),
    )
    outcome = CaseOutcome(case_id="PLN01", suite="diag_planning", trials=[trial])

    report = write_trace_outputs([outcome], tmp_path / "out")

    metrics = json.loads((tmp_path / "out" / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["summary"]["planning_coverage"] == 1.0
    assert metrics["summary"]["runs_analyzed"] == 1
    assert "PLN01" in report


# 功能：requires_planning 推导——simple→False、diag_planning→True、capability→None
def test_requires_planning_derivation() -> None:
    simple = EvalCase(id="S", suite="simple", turns=[{"input": "g"}])
    planning = EvalCase(id="P", suite="diag_planning", turns=[{"input": "g"}])
    plain = EvalCase(id="C", suite="capability", turns=[{"input": "g"}])
    assert requires_planning(simple) is False
    assert requires_planning(planning) is True
    assert requires_planning(plain) is None


# --- 7. simple suite 用例可加载 --------------------------------------------------


# 功能：SIM01/SIM02 通过 schema 校验，且 simple suite 不在 v1 冻结清单范围内
def test_simple_cases_load() -> None:
    base = ROOT / "evals" / "kama_eval" / "cases" / "simple"
    sim01: EvalCase = load_case_file(base / "SIM01" / "case.yaml")
    sim02: EvalCase = load_case_file(base / "SIM02" / "case.yaml")
    assert sim01.suite == "simple" and sim02.suite == "simple"
    forbid01 = sim01.graders[1].config["forbid_events"]
    assert "plan.created" in forbid01
    assert requires_planning(sim01) is False


# 功能：fixture 无 pytest 语法错误的静态用例不触发 hidden grader（SIM 无 grader 目录）
def test_simple_cases_have_no_grader_dir() -> None:
    base = ROOT / "evals" / "kama_eval" / "cases" / "simple"
    assert not (base / "SIM01" / "grader").exists()
    assert not (base / "SIM02" / "grader").exists()


@pytest.mark.parametrize("suite", ["simple"])
def test_suite_not_in_frozen_v1_manifest(suite: str) -> None:
    from evals.kama_eval.baseline import V1_SUITES

    assert suite not in V1_SUITES
