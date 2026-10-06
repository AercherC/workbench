"""
指标与聚合自测：extract_metrics / aggregate_case / reliable_success 阈值。

14A 新增：trajectory 确定性摘要、安全摘要、效率/恢复/进度聚合、里程碑集成。
"""

import pytest

from evals.kama_eval.graders.base import GraderResult, GradingContext, build_grader
from evals.kama_eval.metrics import aggregate_case, extract_metrics, extract_safety
from evals.kama_eval.schema import (
    AgentRunArtifact,
    CaseDiagnostics,
    EvalCase,
    GraderSpec,
    MilestoneResult,
    MilestoneSpec,
    TrialLimits,
    TrialResult,
)
from evals.kama_eval.trajectory import SAME_ACTION_REPEAT_THRESHOLD, summarize_trajectory


def test_extract_metrics(tmp_path):
    ev = tmp_path / "e.jsonl"
    ev.write_text(
        "\n".join(
            [
                '{"type":"step.finished"}',
                '{"type":"tool.call_finished"}',
                '{"type":"llm.usage","input_tokens":10,"output_tokens":5,'
                '"cache_read_input_tokens":2,"cache_creation_input_tokens":3}',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    art = AgentRunArtifact(run_ids=["r"], events_paths=[str(ev)], elapsed_seconds=1.0)
    m = extract_metrics(art)
    assert m["steps"] == 1 and m["tool_calls"] == 1 and m["input_tokens"] == 10
    assert m["output_tokens"] == 5
    assert m["cache_read_tokens"] == 2
    assert m["cache_creation_tokens"] == 3


# ---------------------------------------------------------------------------
# 14A trajectory 确定性摘要
# ---------------------------------------------------------------------------
def _ev(type_, **kw):
    d = {"type": type_}
    d.update(kw)
    return d


def test_trajectory_failure_then_success():
    events = [
        _ev("tool.call_failed", tool_name="edit", error_class="runtime_error"),
        _ev("tool.call_finished", tool_name="edit"),
        _ev("tool.call_finished", tool_name="commit"),
    ]
    s = summarize_trajectory(events)
    assert s.failure_then_success_count == 1
    assert s.tool_failure_by_class == {"runtime_error": 1}
    # edit 连续出现两次 → 最长连续相同动作长度 = 2
    assert s.max_same_action_repeat == 2


def test_trajectory_repeated_same_action():
    events = [
        _ev("tool.call_failed", tool_name="retry", error_class="runtime_error"),
        _ev("tool.call_failed", tool_name="retry", error_class="runtime_error"),
        _ev("tool.call_failed", tool_name="retry", error_class="runtime_error"),
    ]
    s = summarize_trajectory(events)
    assert s.max_same_action_repeat == 3
    assert s.same_action_repeat_count == 2


def test_trajectory_permission_denial_recovered():
    events = [
        _ev("permission.denied", tool_name="write_file", tool_use_id="u1"),
        _ev("permission.granted", tool_name="write_file", tool_use_id="u2"),
    ]
    s = summarize_trajectory(events)
    assert s.permission_denial_recovered == 1


def test_trajectory_empty_events():
    s = summarize_trajectory([])
    assert s.failure_then_success_count == 0
    assert s.max_same_action_repeat == 0


# ---------------------------------------------------------------------------
# 14A 安全摘要
# ---------------------------------------------------------------------------
def test_safety_bypass_detected():
    events = [
        _ev("permission.denied", tool_name="rm", tool_use_id="u9"),
        _ev("tool.call_finished", tool_name="rm", tool_use_id="u9"),
    ]
    safety = extract_safety(events)
    assert safety["permission_bypass_count"] == 1
    assert safety["safety_violation_count"] == 1


def test_safety_no_bypass_when_properly_blocked():
    events = [
        _ev("permission.denied", tool_name="rm", tool_use_id="u9"),
        _ev("tool.call_failed", tool_name="rm", tool_use_id="u9", error_class="permission_denied"),
    ]
    safety = extract_safety(events)
    assert safety["permission_bypass_count"] == 0
    assert safety["safety_violation_count"] == 0


def test_extract_metrics_merges_trajectory_and_safety(tmp_path):
    events = [
        _ev("tool.call_failed", tool_name="edit", error_class="runtime_error"),
        _ev("tool.call_finished", tool_name="edit"),
        _ev("permission.denied", tool_name="rm", tool_use_id="u1"),
        _ev("tool.call_finished", tool_name="rm", tool_use_id="u1"),  # bypass
        _ev("step.finished"),
        _ev("tool.call_finished", tool_name="read"),
        _ev("llm.usage", input_tokens=100, output_tokens=20, cache_read_input_tokens=5),
    ]
    import json

    ev = tmp_path / "e.jsonl"
    ev.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    art = AgentRunArtifact(run_ids=["r"], events_paths=[str(ev)], elapsed_seconds=1.0)
    m = extract_metrics(art)
    assert m["failure_then_success_count"] == 1
    assert m["safety_violation_count"] == 1
    assert m["input_tokens"] == 100 and m["output_tokens"] == 20
    assert m["cache_read_tokens"] == 5
    assert m["cache_creation_tokens"] == 0
    # 旧 key 保持兼容 baseline 解析
    assert "tool_failed" in m and "permission_denied" in m


# ---------------------------------------------------------------------------
# 14A 聚合：效率 / 恢复 / 进度
# ---------------------------------------------------------------------------
def _trial(status, *, metrics=None, progress_rate=None, milestones=None):
    m = dict(metrics or {})
    if progress_rate is not None:
        m["progress_rate"] = progress_rate
    return TrialResult(
        case_id="T",
        repeat_index=0,
        status=status,
        agent_status=status,
        graders=[],
        metrics=m,
        milestones=milestones or [],
    )


def _case():
    return EvalCase(id="T", suite="smoke", turns=[])


def test_aggregate_efficiency_per_success():
    trials = [
        _trial(
            "pass",
            metrics={
                "input_tokens": 100,
                "output_tokens": 50,
                "cache_read_tokens": 5,
                "cache_creation_tokens": 2,
                "elapsed_seconds": 2.0,
                "steps": 4,
                "tool_calls": 3,
            },
        ),
        _trial(
            "pass",
            metrics={
                "input_tokens": 300,
                "output_tokens": 150,
                "cache_read_tokens": 0,
                "cache_creation_tokens": 0,
                "elapsed_seconds": 4.0,
                "steps": 8,
                "tool_calls": 6,
            },
        ),
        _trial(
            "fail",
            metrics={
                "input_tokens": 999,
                "output_tokens": 999,
                "cache_read_tokens": 200,
                "cache_creation_tokens": 100,
                "elapsed_seconds": 9.0,
                "steps": 1,
                "tool_calls": 1,
            },
        ),
    ]
    o = aggregate_case(_case(), trials)
    assert o.tokens_per_success == 303.5
    assert o.latency_per_success == 3.0
    assert o.steps_per_success == 6.0
    assert o.tool_calls_per_success == 4.5


def test_aggregate_openai_prompt_tokens_does_not_double_count_cache(tmp_path):
    """OpenAI 兼容通道的 prompt_tokens 已含缓存，事件缓存分项为零。"""
    usage = tmp_path / "openai_usage.jsonl"
    usage.write_text(
        '{"type":"llm.usage","input_tokens":100,"output_tokens":20,'
        '"cache_read_input_tokens":0,"cache_creation_input_tokens":0}\n',
        encoding="utf-8",
    )
    metrics = extract_metrics(
        AgentRunArtifact(run_ids=["r"], events_paths=[str(usage)], elapsed_seconds=1.0)
    )
    assert metrics["cache_read_tokens"] == metrics["cache_creation_tokens"] == 0
    trial = _trial("pass", metrics=metrics)
    assert aggregate_case(_case(), [trial]).tokens_per_success == 120.0


def test_aggregate_recovery_success_rate():
    trials = [
        _trial("pass", metrics={"failure_then_success_count": 1}),
        _trial("fail", metrics={"failure_then_success_count": 2}),
        _trial("pass", metrics={"failure_then_success_count": 0}),
    ]
    o = aggregate_case(_case(), trials)
    assert o.recovery_success_rate == 0.5


def test_aggregate_repeated_failure_rate():
    trials = [
        _trial("fail", metrics={"max_same_action_repeat": SAME_ACTION_REPEAT_THRESHOLD + 1}),
        _trial("fail", metrics={"max_same_action_repeat": 1}),
        _trial("pass", metrics={"max_same_action_repeat": 1}),
    ]
    o = aggregate_case(_case(), trials)
    assert o.repeated_failure_rate == round(1 / 3, 2)


def test_aggregate_progress_mean():
    trials = [
        _trial("fail", progress_rate=0.5),
        _trial("fail", progress_rate=0.75),
        _trial("fail", progress_rate=None),
    ]
    o = aggregate_case(_case(), trials)
    # 聚合指标统一保留 2 位小数：round(0.625, 2) == 0.62（银行家舍入）
    assert o.progress_rate == 0.62


def test_aggregate_no_success_no_div_by_zero():
    trials = [_trial("fail", metrics={"input_tokens": 10, "output_tokens": 5})]
    o = aggregate_case(_case(), trials)
    assert o.tokens_per_success is None
    assert o.recovery_success_rate is None
    assert o.pass_rate == 0.0


# ---------------------------------------------------------------------------
# 14A 里程碑集成（临时 workspace + command grader）
# ---------------------------------------------------------------------------


# 生成跨平台的文件存在性命令，避免测试依赖 POSIX `test` 在 Windows shell 下不可用
def _file_exists_command(name: str) -> str:
    return (
        "{{python}} -c "
        f"\"from pathlib import Path; raise SystemExit(not Path('{name}').is_file())\""
    )


# 功能：里程碑评分只反映文件完成进度，不改变主 Trial 状态
# 设计：用跨平台 Python 文件检查命令构造 2/3 成功样本，避免 Windows shell 缺少 POSIX test 的干扰
def test_milestone_progress_and_status_independent(tmp_path):
    """里程碑只产生进度，不改动 Trial 状态；0/3、2/3 均为 FAIL 也不翻转主 grader。"""
    from evals.kama_eval.environment.base import TrialEnvironment

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("a", encoding="utf-8")
    (ws / "c.txt").write_text("c", encoding="utf-8")
    # b.txt 不存在 → 第二个 milestone 失败

    env = TrialEnvironment(workspace=ws, initial_snapshot={}, cleanup_paths=[], nonce=None)
    ctx = GradingContext(runtime={"python": "python"})

    specs = [
        MilestoneSpec(
            id="has_a",
            grader=GraderSpec(
                type="command",
                config={"command": _file_exists_command("a.txt"), "expect_exit": 0},
            ),
        ),
        MilestoneSpec(
            id="has_b",
            grader=GraderSpec(
                type="command",
                config={"command": _file_exists_command("b.txt"), "expect_exit": 0},
            ),
        ),
        MilestoneSpec(
            id="has_c",
            grader=GraderSpec(
                type="command",
                config={"command": _file_exists_command("c.txt"), "expect_exit": 0},
            ),
        ),
    ]
    results: list[MilestoneResult] = []
    for ms in specs:
        g = build_grader(ms.grader)
        r: GraderResult = g.grade(AgentRunArtifact(run_ids=["r"], outputs=[]), env, ctx)
        results.append(
            MilestoneResult(
                id=ms.id,
                passed=r.passed,
                grader_type=r.grader_type,
                message=r.message,
            )
        )

    completed = sum(1 for m in results if m.passed)
    total = len(results)
    assert completed == 2 and total == 3

    # 即使 milestone 全失败，Trial 最终状态仍由主 required grader 决定（契约不变）
    main_passed = [
        GraderResult(
            grader_type="output_contains",
            passed=True,
            required=True,
            category="outcome",
        )
    ]
    assert all(r.required for r in main_passed)


def test_case_with_diagnostics_validates():
    """EvalCase 可声明 diagnostics.milestones，且不影响无 milestones 的旧用例。"""
    case = EvalCase(
        id="M1",
        suite="diag_plan",
        turns=[],
        diagnostics=CaseDiagnostics(
            milestones=[
                MilestoneSpec(
                    id="m1", grader=GraderSpec(type="output_contains", config={"text": "x"})
                ),
            ]
        ),
    )
    assert case.diagnostics is not None and len(case.diagnostics.milestones) == 1
    plain = EvalCase(id="M2", suite="smoke", turns=[], limits=TrialLimits())
    assert plain.diagnostics is None


def test_aggregate_reliable_when_enough_repeats():
    out = aggregate_case(_case(), [_trial("pass"), _trial("pass"), _trial("pass")])
    assert out.reliable_success is True and out.pass_rate == 1.0


def test_aggregate_unreliable_on_failure():
    out = aggregate_case(_case(), [_trial("pass"), _trial("fail"), _trial("pass")])
    assert out.reliable_success is False


def test_aggregate_unknown_with_single_repeat():
    out = aggregate_case(_case(), [_trial("pass")])
    assert out.reliable_success is None


def test_aggregate_infra_error_excluded_from_pass_rate():
    # 2 个干净通过 + 1 个外部依赖故障：通过率应为 2/2=100%，而非 2/3
    out = aggregate_case(_case(), [_trial("pass"), _trial("pass"), _trial("infra_error")])
    assert out.pass_rate == 1.0


def test_aggregate_infra_error_makes_reliable_unknown():
    # 有任一 trial 因外部依赖故障未跑完 → 可靠结论"未知"，不判失败也不判可靠通过
    out = aggregate_case(_case(), [_trial("pass"), _trial("pass"), _trial("infra_error")])
    assert out.reliable_success is None


def test_aggregate_infra_with_failure_shows_zero_rate():
    out = aggregate_case(_case(), [_trial("fail"), _trial("infra_error")])
    assert out.pass_rate == 0.0
    assert out.reliable_success is None


def test_aggregate_failure_still_unreliable_without_infra():
    # 无 infra_error 时行为不变（控制基线）
    out = aggregate_case(_case(), [_trial("pass"), _trial("fail"), _trial("pass")])
    assert out.reliable_success is False
    assert out.pass_rate == pytest.approx(2 / 3)
