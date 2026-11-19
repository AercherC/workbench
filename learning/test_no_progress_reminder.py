"""覆盖无进展提醒的连续判定、重置、离线回放及配对计划。"""
from __future__ import annotations

import asyncio

from learning import real_bugs_eval
from learning.no_progress_reminder import (
    REMINDER_TEXT,
    NoProgressReminderHook,
    analyze_observations,
    observations_with_arguments,
)
from nanobot.agent.hook import AgentHookContext
from nanobot.agent.tools.base import ToolResult
from nanobot.providers.base import ToolCallRequest


def _context(
    iteration: int,
    *,
    call_id: str,
    name: str = "exec",
    arguments: dict | None = None,
    result: str = "same output",
    failed: bool = False,
    calls: int = 1,
) -> AgentHookContext:
    """构造 Runner after_iteration 实际提供的单轮数据形状。"""
    arguments = arguments or {"command": "pytest -q"}
    return AgentHookContext(
        iteration=iteration,
        messages=[],
        tool_calls=[ToolCallRequest(f"{call_id}-{index}", name, arguments) for index in range(calls)],
        tool_results=[ToolResult(result, is_error=failed) for _ in range(calls)],
        tool_events=[{"name": name, "status": "error" if failed else "ok"} for _ in range(calls)],
    )


def test_third_identical_successful_exec_adds_one_reminder_after_tool_replies():
    """第三次相同成功结果触发提醒，后续相同调用不重复注入。"""
    hook = NoProgressReminderHook()
    contexts = [_context(index, call_id=f"call-{index}") for index in range(4)]
    for context in contexts[:2]:
        asyncio.run(hook.after_iteration(context))
        assert context.messages == []
    asyncio.run(hook.after_iteration(contexts[2]))
    assert contexts[2].messages == [{"role": "user", "content": REMINDER_TEXT}]
    asyncio.run(hook.after_iteration(contexts[3]))
    assert contexts[3].messages == []
    assert hook.evidence()["reminder_count"] == 1
    assert hook.trigger_iteration == 2
    assert hook.trigger_tool_call_ids == ["call-0-0", "call-1-0", "call-2-0"]


def test_json_object_key_order_does_not_break_the_streak():
    """比较参数时排序嵌套 JSON 对象键，命令与结果仍逐字相同。"""
    hook = NoProgressReminderHook()
    calls = [
        _context(0, call_id="one", arguments={"command": "x", "options": {"b": 2, "a": 1}}),
        _context(1, call_id="two", arguments={"options": {"a": 1, "b": 2}, "command": "x"}),
        _context(2, call_id="three", arguments={"command": "x", "options": {"b": 2, "a": 1}}),
    ]
    for context in calls:
        asyncio.run(hook.after_iteration(context))
    assert calls[-1].messages == [{"role": "user", "content": REMINDER_TEXT}]


def test_changed_results_parameters_failures_other_tools_and_empty_iterations_reset():
    """任何不合格动作都会清空计数，后续只能从新连续段重新累计。"""
    breakers = [
        _context(2, call_id="changed-params", arguments={"command": "pytest -q -x"}),
        _context(2, call_id="changed-output", result="different output"),
        _context(2, call_id="failed", failed=True),
        _context(2, call_id="read", name="read_file"),
        _context(2, call_id="edit", name="edit_file"),
        _context(2, call_id="multi", calls=2),
        AgentHookContext(iteration=2, messages=[]),
    ]
    for index, breaker in enumerate(breakers):
        hook = NoProgressReminderHook()
        asyncio.run(hook.after_iteration(_context(0, call_id=f"{index}-a")))
        asyncio.run(hook.after_iteration(_context(1, call_id=f"{index}-b")))
        asyncio.run(hook.after_iteration(breaker))
        final = _context(3, call_id=f"{index}-final")
        asyncio.run(hook.after_iteration(final))
        assert final.messages == []
        assert hook.evidence()["reminder_count"] == 0


def test_hook_state_is_independent_per_trial():
    """新 trial 使用新 hook 时不继承前一题的连续状态。"""
    first = NoProgressReminderHook()
    second = NoProgressReminderHook()
    for index in range(2):
        asyncio.run(first.after_iteration(_context(index, call_id=f"first-{index}")))
    final = _context(0, call_id="second-0")
    asyncio.run(second.after_iteration(final))
    assert final.messages == []
    assert second.evidence()["reminder_count"] == 0


def test_offline_replay_uses_full_successful_exec_observations():
    """保存轨迹的全量参数和返回字符串产生预期首触发位置与重复数。"""
    observations = [
        {"iteration": iteration, "tool_call_id": f"call-{iteration}", "name": "exec",
         "status": "tool.completed", "error": None, "arguments": {"command": "pytest -q"},
         "result": "exit_code=1\n1 failed\n"}
        for iteration in range(32, 40)
    ]
    replay = analyze_observations(observations)
    assert replay == {
        "repeated_call_count": 7,
        "trigger_iteration": 34,
        "trigger_tool_call_ids": ["call-32", "call-33", "call-34"],
        "reminder_count": 1,
    }
    observations[4]["result"] = "changed output"
    assert analyze_observations(observations)["trigger_iteration"] == 34
    observations[0]["status"] = "tool.failed"
    assert analyze_observations(observations)["trigger_iteration"] == 35


def test_offline_replay_resets_at_iteration_gaps_like_online_hook():
    """保存轨迹略过无工具迭代时，离线连续段与线上状态保持一致。"""
    observations = [
        {"iteration": iteration, "tool_call_id": f"call-{iteration}", "name": "exec",
         "status": "tool.completed", "error": None, "arguments": {"command": "pytest -q"},
         "result": "same output"}
        for iteration in (0, 2, 3)
    ]
    replay = analyze_observations(observations)
    assert replay["reminder_count"] == 0
    assert replay["trigger_iteration"] is None
    assert replay["repeated_call_count"] == 1

    contexts = [
        _context(0, call_id="call-0"),
        AgentHookContext(iteration=1, messages=[]),
        _context(2, call_id="call-2"),
        _context(3, call_id="call-3"),
    ]
    hook = NoProgressReminderHook()
    for context in contexts:
        asyncio.run(hook.after_iteration(context))
    assert hook.evidence()["reminder_count"] == 0

    observations.append({
        "iteration": 4, "tool_call_id": "call-4", "name": "exec",
        "status": "tool.completed", "error": None, "arguments": {"command": "pytest -q"},
        "result": "same output",
    })
    assert analyze_observations(observations)["trigger_iteration"] == 4
    final = _context(4, call_id="call-4")
    asyncio.run(hook.after_iteration(final))
    assert hook.trigger_iteration == 4
    assert final.messages == [{"role": "user", "content": REMINDER_TEXT}]


def test_saved_replay_joins_full_arguments_without_using_truncated_event_detail():
    """回放从 SDK 事件取完整参数，并始终用 observation 的完整返回文本。"""
    events = [{"type": "tool.started", "iteration": 5, "tool_call_id": "call-5",
               "arguments": {"command": "pytest -q"}, "metadata": {"detail": "truncated"}}]
    observations = [{"iteration": 5, "tool_call_id": "call-5", "name": "exec",
                     "status": "tool.completed", "error": None, "result": "full output"}]
    merged = observations_with_arguments(events, observations)
    assert merged[0]["arguments"] == {"command": "pytest -q"}
    assert merged[0]["result"] == "full output"


def test_paired_holdout_schedule_alternates_order_for_all_fifty_tasks():
    """保留集按冻结题本顺序形成 25 个 AB 与 25 个 BA 配对。"""
    tasks = [{"id": f"task-{index:02d}"} for index in range(50)]
    schedule = real_bugs_eval.paired_ab_schedule(tasks)
    assert len(schedule) == 100
    assert schedule[:4] == [(tasks[0], "A"), (tasks[0], "B"), (tasks[1], "B"), (tasks[1], "A")]
    assert sum(schedule[index * 2][1:] == ("A",) for index in range(50)) == 25
    assert sum(schedule[index * 2][1:] == ("B",) for index in range(50)) == 25


def test_paired_summary_keeps_incomplete_pairs_and_reports_four_outcomes():
    """配对统计只对双方有效 pass/fail 计结局，并保留缺失题。"""
    schedule = [{"task_id": task_id, "variant": variant}
                for task_id in ("one", "two", "three", "four", "five")
                for variant in (("A", "B") if task_id in {"one", "three"} else ("B", "A"))]
    items = []
    for task_id, a, b in (("one", "pass", "pass"), ("two", "fail", "pass"),
                          ("three", "pass", "fail"), ("four", "fail", "fail")):
        for variant, outcome in (("A", a), ("B", b)):
            items.append({"task_id": task_id, "variant": variant, "trial_validity": "valid",
                          "grade_outcome": outcome, "usage": {"source": "reported", "reported_tokens": 100}})
    result = {"configuration": {"variant_schedule": schedule}, "items": items, "not_started": [],
              "counts": {"N_attempt": 7, "N_invalid": 0, "unfinished_or_unknown": 0}}
    paired = real_bugs_eval.paired_ab_summary(result)
    assert paired["outcomes"] == {"both_pass": 1, "A_fail_B_pass": 1, "A_pass_B_fail": 1, "both_fail": 1}
    assert paired["valid_pairs"] == 4
    assert paired["incomplete_or_invalid_pairs"] == 1
    assert paired["repair_rate_difference_B_minus_A"] == 0
    assert paired["mcnemar_exact_two_sided_p"] == 1

