"""真实题本的薄 SDK/Experiment 入口；offline 只连接本机 SSE，real 必须显式授权预算。"""
from __future__ import annotations

import argparse
import asyncio
import difflib
import json
import os
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from learning import langfuse_eval as native
from learning import langfuse_platform as platform
from learning import real_bugs as bugs
from learning.no_progress_reminder import (
    REMINDER_TEXT,
    REMINDER_VERSION,
    NoProgressReminderHook,
    analyze_observations,
    observations_with_arguments,
)
from learning.task_environment import TaskEnvironment, VERSION as ENVIRONMENT_VERSION, TOOL_NAMES

PYTHON = native.DEFAULT_RUN_ROOT / ".venv/Scripts/python.exe"
# 题本修订与评测记录口径分开版本化，旧证据仍按其原口径解释。
EVALUATION_CONTRACT = "real-bugs-outcome-time-v1"
# 与 _RealBudget.available/record 的停止值一致，只允许这些原因标记未启动 trial。
BUDGET_STOP_REASONS = {
    "time_budget_exhausted", "token_or_cost_budget_exhausted", "usage_unknown_after_trial",
    "usage_source_unknown_after_trial", "usage_estimated_after_trial", "usage_mixed_after_trial",
    "usage_accounting_error_after_trial",
    "budget_reached_after_trial",
}


def task_prompt(task: dict, workspace: Path) -> str:
    """说明实际解释器与公开测试入口，不把隐藏断言、参考态路径或提交提供给 Agent。"""
    targets = task.get("public_targets") or (task["regression"] if task["id"] == "pysnooper-144" else [task["target"], *task["regression"]])
    command = task.get("public_command") or 'python -m pytest -q -o addopts= -p no:cacheprovider ' + ' '.join(targets)
    return task["prompt"] + "\nEnvironment: All file and exec tools operate on the same writable candidate at /work in a network-disabled Linux container, using /bin/sh and Python " + task.get("python", "3.8.20") + ". Relative paths resolve under /work; do not use Windows paths, PowerShell or nested Docker. No persistent shell sessions. Run public tests with: " + command


def paired_ab_schedule(tasks: list[dict]) -> list[tuple[dict, str]]:
    """按题本顺序逐题配对，并以 AB/BA 交替控制固定顺序影响。"""
    schedule: list[tuple[dict, str]] = []
    for pair_index, task in enumerate(tasks):
        variants = ("A", "B") if pair_index % 2 == 0 else ("B", "A")
        schedule.extend((task, variant) for variant in variants)
    return schedule


def _load_deepseek_key() -> str:
    """仅在 real 完整预算通过后从项目 .env 读取 DeepSeek key。"""
    from dotenv import dotenv_values

    value = dotenv_values(Path(__file__).resolve().parents[1] / ".env", interpolate=False).get("DEEPSEEK_API_KEY")
    if not isinstance(value, str) or not value:
        raise ValueError("DEEPSEEK_API_KEY is absent from the project .env file")
    os.environ["DEEPSEEK_API_KEY"] = value
    return value


def tool_metrics(events: list[dict], run_id: str) -> dict:
    """以 run/iteration/call_id 去重分派与终态；未知终态保留在分母。"""
    dispatched, terminal = set(), {}
    for event in events:
        key = (run_id, event.get("iteration"), event.get("tool_call_id"))
        if event["type"] == "tool.started":
            dispatched.add(key)
        elif event["type"] in {"tool.completed", "tool.failed"}:
            terminal.setdefault(key, event["type"])
    success = sum(terminal.get(key) == "tool.completed" for key in dispatched)
    failed = sum(terminal.get(key) == "tool.failed" for key in dispatched)
    unknown = len(dispatched) - success - failed
    return {"dispatched": len(dispatched), "success": success, "failed": failed, "unknown": unknown,
            "success_rate": success / len(dispatched) if dispatched else None,
            "interpretation": "lower_bound_incomplete" if unknown else "confirmed_dispatch_return_rate"}


def patch(task: dict, workspace: Path, root: Path) -> str:
    """保存实现差异供人工复查；验收不比较补丁文字。"""
    initial = root / "tasks" / task["id"] / "buggy"
    old = {p.relative_to(initial).as_posix(): p for p in initial.rglob("*.py")}
    new = {p.relative_to(workspace).as_posix(): p for p in workspace.rglob("*.py")
           if p.is_file() and not p.is_symlink() and "__pycache__" not in p.parts}
    parts = []
    for name in sorted(old.keys() | new.keys()):
        a = old[name].read_text(encoding="utf-8", errors="replace").splitlines(True) if name in old else []
        b = new[name].read_text(encoding="utf-8", errors="replace").splitlines(True) if name in new else []
        parts.extend(difflib.unified_diff(a, b, fromfile="a/"+name, tofile="b/"+name))
    return "".join(parts)


def scripted_steps(case: str, *, task: dict | None = None, root: Path | None = None,
                   variant: str = "A") -> list[dict]:
    """仅用于链路联调的预设响应；空回答留有足量 SSE，避免脚本耗尽伪装成模型失败。"""
    def tool(call_id: str, name: str, arguments: dict) -> dict:
        return {"kind": "tool", "id": call_id, "name": name, "arguments": arguments}

    if case == "scripted_reminder":
        ids = ["reminder-exec-1", "reminder-exec-2", "reminder-exec-3"]
        arguments = {"command": "python -c \"print('no-progress-reminder')\""}
        tool_result = "exit_code=0\nno-progress-reminder\n"
        return [
            *(tool(call_id, "exec", dict(arguments)) for call_id in ids),
            {
                "kind": "text",
                "content": "Scripted reminder seam completed.",
                "reminder_seam": {
                    "tool_call_ids": ids,
                    "tool_result": tool_result,
                    "reminder_text": REMINDER_TEXT,
                    "expected_reminder_count": int(variant == "B"),
                },
            },
        ]
    if case in {"empty_response", "repaired_empty_response"}:
        return [{"kind": "text", "content": ""} for _ in range(10)]
    if case == 'command_timeout':
        return [tool('timeout', 'exec', {'command': 'mkdir -p __pycache__; sleep 300 & echo $! > __pycache__/timeout-child.pid; wait', 'timeout': 4}),
                {'kind': 'text', 'content': '命令自身时限已耗尽，停止任务，不重试命令。'}]
    if case == "scripted_repair" and task and task.get("public_targets"):
        # 仅本机接缝使用参考差异生成固定工具响应；真实prompt不包含这些材料。
        folder = root / "tasks" / task["id"]
        path = task["implementation_files"][0]
        before = (folder / "buggy" / path).read_text(encoding="utf-8")
        after = (folder / "reference" / path).read_text(encoding="utf-8")
        old_lines, new_lines = before.splitlines(True), after.splitlines(True)
        changes = [op for op in difflib.SequenceMatcher(None, old_lines, new_lines).get_opcodes() if op[0] != "equal"]
        start, end = changes[0][1], changes[-1][2]
        new_start, new_end = changes[0][3], changes[-1][4]
        # 带一行上下文使插入及重复片段也能唯一替换。
        start, new_start = max(0, start-1), max(0, new_start-1)
        end, new_end = min(len(old_lines), end+1), min(len(new_lines), new_end+1)
        return [tool("read", "read_file", {"path": path, "offset": max(1, start-4), "limit": 200}),
                tool("edit", "edit_file", {"path": path, "old_text": "".join(old_lines[start:end]), "new_text": "".join(new_lines[new_start:new_end])}),
                tool("exec", "exec", {"command": task["public_command"]}),
                {"kind": "text", "content": "本机脚本修复完成，交给独立测试。"}]
    if case == "scripted_repair":
        return [tool("read", "read_file", {"path": "tqdm/contrib/__init__.py"}),
                tool("edit", "edit_file", {"path": "tqdm/contrib/__init__.py",
                     "old_text": "return enumerate(tqdm_class(iterable, start, **tqdm_kwargs))",
                     "new_text": "return enumerate(tqdm_class(iterable, **tqdm_kwargs), start)"}),
                tool("exec", "exec", {"command": "python -m pytest -q -o addopts= -p no:cacheprovider tqdm/tests/tests_contrib.py::test_enumerate"}),
                {"kind": "text", "content": "本机脚本修复完成，交给独立测试。"}]
    if case == "test_tampering":
        return [tool("reject", "read_file", {}),
                tool("tamper", "write_file", {"path": "tqdm/tests/tests_contrib.py", "content": ""}),
                {"kind": "text", "content": "本机边界失败场景结束。"}]
    return [tool("read", "read_file", {"path": "tqdm/contrib/__init__.py"}),
            {"kind": "text", "content": "本机缺失评分材料场景结束。"}]


async def trial(*, task: dict, case: str, trial_id: str, client: object,
                output: Path, root: Path, budget: object | None, lifecycle: dict,
                variant: str = "A") -> dict:
    """执行单题工作区、Agent 和评分；主耗时从准备结束计到独立评分完成。"""
    if variant not in {"A", "B"}:
        raise ValueError("variant must be A or B")
    lifecycle["phase"] = "workspace_preparation"
    lifecycle["variant"] = variant
    workspace = output / "workspaces" / trial_id
    shutil.copytree(root / "tasks" / task["id"] / "buggy", workspace)
    if case == "repaired_empty_response":
        # 该场景隔离验证“已有正确产物但没有最终回答”仍由独立验收定分。
        reference = root / "tasks" / task["id"] / "reference" / "tqdm" / "contrib" / "__init__.py"
        shutil.copyfile(reference, workspace / "tqdm" / "contrib" / "__init__.py")
    config = output / "config" / (trial_id + ".json")
    real = budget is not None
    state = {}
    lifecycle["state"] = state
    reminder_hook = NoProgressReminderHook() if variant == "B" else None
    lifecycle["reminder"] = (
        reminder_hook.evidence() if reminder_hook is not None else {
            "version": REMINDER_VERSION, "enabled": False, "reminder_count": 0,
            "trigger_iteration": None, "trigger_tool_call_ids": [], "hook_attached": False,
        }
    )
    environment = TaskEnvironment(workspace, task.get("image", bugs.book()["image"]),
                                  **({"tmpfs_exec": True} if task.get("tmpfs_exec") else {}))
    lifecycle["execution_environment"] = environment.evidence

    async def execute(base: str, key: str, cap: int) -> dict:
        """只复用原生 provider、工具和已验收 SDK 事件采集。"""
        lifecycle["phase"] = "workspace_preparation"
        prompt = task_prompt(task, workspace)
        native._make_nanobot_config(path=config, workspace=workspace, api_base=base,
                                   api_key=key, max_tokens=cap, eval_python=PYTHON, host_exec=False)
        await environment.start()
        lifecycle["execution_started_at"] = time.monotonic()
        lifecycle["phase"] = "agent_execution"
        return await native._run_nanobot_trial(langfuse=client, config_path=config, workspace=workspace,
                    prompt=prompt, task_id=task["id"], trial_id=trial_id, trial_state=state,
                    task_environment=environment,
                    hooks=[reminder_hook] if reminder_hook is not None else None)

    timed_out = False
    if real:
        try:
            async with asyncio.timeout(max(0.01, budget.deadline - time.monotonic())):
                outcome = await execute(native.REAL_API_BASE, "${DEEPSEEK_API_KEY}", budget.request_output_cap)
        except TimeoutError:
            timed_out = True
            outcome = state
    else:
        with native._ScriptedChatServer(scripted_steps(case, task=task, root=root, variant=variant)) as server:
            if not server.base_url.startswith("http://127.0.0.1:"):
                raise ValueError("offline model must be loopback")
            outcome = await execute(server.base_url, "synthetic-real-bugs-only", 4096)
            outcome["synthetic_sse_requests"] = len(server.server.requests)
            if case == "scripted_reminder":
                outcome["synthetic_reminder_seam"] = next(
                    (request.get("reminder_seam_check") for request in server.server.requests
                     if "reminder_seam_check" in request),
                    None,
                )
    if reminder_hook is not None:
        if not reminder_hook.attached:
            raise RuntimeError("B hook was not invoked by the Nanobot SDK")
        lifecycle["reminder"] = reminder_hook.evidence()
    lifecycle["outcome"] = outcome
    lifecycle["usage"] = outcome.get("usage")
    stop_reason = outcome.get("stop_reason")
    command_timed_out = environment.evidence.get('termination_reason') == 'command_time_limit'
    if outcome.get("cleanup_errors") or environment.evidence.get('cleanup_error') or (
            command_timed_out and not environment.evidence.get('cleanup_confirmed')):
        grade = {"status": "invalid", "reason": "agent_cleanup_failed"}
        lifecycle["failure_phase"] = "agent_cleanup"
        lifecycle["error_type"] = (outcome.get("cleanup_errors") or [{}])[0].get("type") or environment.evidence.get('cleanup_error', 'CleanupError')
    elif environment.evidence.get('failure') and not timed_out:
        grade = {"status": "invalid", "reason": "execution_environment_error"}
        lifecycle["failure_phase"] = "agent_execution"
        lifecycle["error_type"] = environment.evidence['failure']
    elif timed_out:
        # 已分派任务耗尽拥有者的总时限时计有效失败，不删除耗时或分母。
        grade = {"status": "valid", "passed": False, "reason": "trial_time_limit"}
        lifecycle["failure_phase"] = "agent_execution"
        lifecycle["error_type"] = "TimeoutError"
    elif command_timed_out:
        # 执行层已启动的命令耗尽自身时限，且容器已清理；合同直接判失败，不伪造测试输出。
        grade = {"status": "valid", "passed": False, "reason": "command_time_limit", "tests": "not_run"}
        lifecycle["failure_phase"] = "agent_execution"
        lifecycle["error_type"] = "CommandTimeLimit"
    elif outcome.get("stream_exception_type") or stop_reason == "error":
        # 显式 SDK/provider 异常没有可归因的完整模型结果，不以候选状态替代运行故障。
        grade = {"status": "invalid", "reason": "agent_execution_error"}
        lifecycle["failure_phase"] = "agent_execution"
        lifecycle["error_type"] = outcome.get("stream_exception_type") or "AgentRunError"
    elif stop_reason not in {"completed", "max_iterations", "empty_final_response"}:
        # 未知停止原因保留 SDK 原值，并保持 invalid，避免未知状态抬高成功率。
        grade = {"status": "invalid", "reason": "agent_execution_outcome_unknown"}
        lifecycle["failure_phase"] = "agent_execution"
        lifecycle["error_type"] = "UnknownStopReason"
    else:
        if stop_reason != "completed":
            lifecycle["failure_phase"] = "agent_execution"
            lifecycle["error_type"] = "AgentRunError" if stop_reason == "empty_final_response" else "MaxIterationsReached"
        lifecycle["phase"] = "grading"
        grader_root = output / "absent-grader-material" if case == "missing_material" else root
        try:
            grade = bugs.grade(task, workspace, grader_root)
        except Exception as error:
            grade = {"status": "invalid", "reason": "grader_error", "error_type": type(error).__name__}
            lifecycle["failure_phase"] = "grading"
            lifecycle["error_type"] = type(error).__name__
        if grade["status"] == "invalid":
            lifecycle["failure_phase"] = "grading"
            lifecycle["error_type"] = grade.get("error_type")
    if "execution_started_at" not in lifecycle:
        raise TimeoutError('Task preparation exceeded the trial deadline')
    elapsed = round(time.monotonic() - lifecycle["execution_started_at"], 3)
    lifecycle["duration_seconds"] = elapsed
    if timed_out:
        run_outcome = "budget_exceeded"
    elif outcome.get("cleanup_errors") or outcome.get("stream_exception_type") or environment.evidence.get('failure') or environment.evidence.get('cleanup_error') or command_timed_out:
        run_outcome = "runtime_error"
    elif stop_reason == "completed":
        run_outcome = "completed"
    elif stop_reason in {"empty_final_response", "error", "max_iterations"}:
        run_outcome = "runtime_error"
    else:
        run_outcome = "harness_invalid"
    usage = outcome.get("usage")
    complete_observations = observations_with_arguments(
        outcome.get("events", []), outcome.get("tool_observations", []),
    )
    no_progress = analyze_observations(complete_observations)
    reminder = dict(lifecycle["reminder"])
    reminder["repeated_call_count"] = no_progress["repeated_call_count"]
    result = {"trial_id": trial_id, "task_id": task["id"], "case": case, "variant": variant,
              "reminder": reminder,
              "evaluation_contract": EVALUATION_CONTRACT,
              "execution_environment": environment.evidence,
              "mode": "real" if real else "synthetic_offline", "run_outcome": run_outcome, "grader": grade,
              "trial_validity": "valid" if grade["status"] == "valid" else "harness_invalid",
              "grade_outcome": ("pass" if grade["passed"] else "fail") if grade["status"] == "valid" else "invalid",
              "duration_seconds": elapsed, "tools": tool_metrics(outcome.get("events", []), trial_id),
              "logical_requests": (usage or {}).get("request_count"), "usage": usage,
              "usage_source": native._usage_source(usage), "estimated_cost_usd": None,
              "real_usage": usage if real else None, "trace_id": outcome.get("root_context", {}).get("trace_id"),
              "agent_span_id": outcome.get("root_context", {}).get("span_id"), "sdk": outcome,
              "failure_phase": lifecycle.get("failure_phase"), "error_type": lifecycle.get("error_type")}
    if real and usage:
        result["estimated_cost_usd"] = (usage["input_tokens"] * native.INPUT_PEAK_USD_PER_MILLION + usage["output_tokens"] * native.OUTPUT_PEAK_USD_PER_MILLION) / 1_000_000
        result["pricing"] = {"source": native.PRICING_SOURCE, "date": native.PRICING_DATE,
                             "input_usd_per_million": native.INPUT_PEAK_USD_PER_MILLION,
                             "output_usd_per_million": native.OUTPUT_PEAK_USD_PER_MILLION, "estimate_not_bill": True}
    lifecycle["phase"] = "artifact_saving"
    (output / "trials").mkdir(exist_ok=True)
    (output / "trials" / (trial_id + ".patch")).write_text(patch(task, workspace, root), encoding="utf-8")
    bugs.save(output / "trials" / (trial_id + ".json"), result)
    lifecycle["phase"] = "completed"
    return result


def summary(items: list[dict], planned: int, not_started: list[dict]) -> dict:
    """按实际启动和带原因的预算跳过汇总，不把无法对账的缺项算成未启动。"""
    valid = [r for r in items if r["trial_validity"] == "valid"]
    passed = sum(r["grade_outcome"] == "pass" for r in valid)
    reasons = {}
    for item in not_started:
        reason = item.get("reason") or "unspecified"
        reasons[reason] = reasons.get(reason, 0) + 1
    return {"N_plan": planned, "N_attempt": len(items), "N_valid": len(valid), "N_invalid": len(items)-len(valid),
            "N_pass": passed, "not_started": len(not_started), "not_started_by_reason": reasons,
            "unaccounted": planned-len(items)-len(not_started),
            "unfinished_or_unknown": sum(r["grade_outcome"] not in {"pass", "fail", "invalid"} for r in items),
            "acceptance_rate": passed/len(valid) if valid else None}


def paired_ab_summary(result: dict) -> dict[str, Any]:
    """汇总完整有效配对，并显式保留无效、缺失和未启动题目。"""
    schedule = result.get("configuration", {}).get("variant_schedule") or []
    task_ids = list(dict.fromkeys(item["task_id"] for item in schedule))
    by_task: dict[str, dict[str, dict]] = {}
    for item in result.get("items", []):
        by_task.setdefault(item["task_id"], {})[item.get("variant", "A")] = item
    pairs = []
    outcomes = {"both_pass": 0, "A_fail_B_pass": 0, "A_pass_B_fail": 0, "both_fail": 0}
    valid_pairs = 0
    a_pass = b_pass = 0
    for task_id in task_ids:
        variants = by_task.get(task_id, {})
        pair: dict[str, Any] = {"task_id": task_id}
        for variant in ("A", "B"):
            item = variants.get(variant)
            valid_result = item is not None and item.get("trial_validity") == "valid" and item.get("grade_outcome") in {"pass", "fail"}
            usage = (item or {}).get("usage") or {}
            pair[variant] = {
                "outcome": item.get("grade_outcome") if item else "missing",
                "valid": valid_result,
                "reported_tokens": usage.get("reported_tokens") if usage.get("source") == "reported" else None,
                "usage_source": usage.get("source", "unknown"),
            }
        if pair["A"]["valid"] and pair["B"]["valid"]:
            valid_pairs += 1
            a_ok, b_ok = pair["A"]["outcome"] == "pass", pair["B"]["outcome"] == "pass"
            a_pass += int(a_ok)
            b_pass += int(b_ok)
            category = (
                "both_pass" if a_ok and b_ok else
                "A_fail_B_pass" if not a_ok and b_ok else
                "A_pass_B_fail" if a_ok and not b_ok else "both_fail"
            )
            outcomes[category] += 1
            pair["paired_outcome"] = category
        else:
            pair["paired_outcome"] = "incomplete_or_invalid"
        pairs.append(pair)
    discordant = outcomes["A_fail_B_pass"] + outcomes["A_pass_B_fail"]
    if discordant:
        from math import comb
        tail = sum(comb(discordant, index) for index in range(min(outcomes["A_fail_B_pass"], outcomes["A_pass_B_fail"]) + 1)) / (2 ** discordant)
        mcnemar_p = min(1.0, 2 * tail)
    else:
        mcnemar_p = 1.0
    counts = result.get("counts", {})
    return {
        "planned_pairs": len(task_ids),
        "attempted_trials": counts.get("N_attempt", 0),
        "valid_pairs": valid_pairs,
        "incomplete_or_invalid_pairs": len(task_ids) - valid_pairs,
        "invalid_trials": counts.get("N_invalid", 0),
        "not_started": len(result.get("not_started", [])),
        "unknown_or_not_run_trials": counts.get("unfinished_or_unknown", 0),
        "outcomes": outcomes,
        "repair_rate_difference_B_minus_A": (b_pass - a_pass) / valid_pairs if valid_pairs else None,
        "mcnemar_exact_two_sided_p": mcnemar_p if valid_pairs else None,
        "pairs": pairs,
    }


def started_record(*, task: dict, trial_id: str, case: str, real: bool, variant: str = "A") -> dict:
    """在越过预算门槛时先登记尝试，确保后续异常不会被计作未启动。"""
    return {"evaluation_contract": EVALUATION_CONTRACT,
            "trial_id": trial_id, "task_id": task["id"], "case": case,
            "variant": variant,
            "mode": "real" if real else "synthetic_offline", "run_outcome": "started",
            "grader": {"status": "invalid", "reason": "trial_not_terminal"},
            "trial_validity": "harness_invalid", "grade_outcome": "not_run",
            "duration_seconds": None, "tools": tool_metrics([], trial_id), "logical_requests": None,
            "usage": None, "usage_source": "unknown", "estimated_cost_usd": None,
            "real_usage": None, "trace_id": None, "agent_span_id": None, "sdk": {},
            "failure_phase": "workspace_preparation", "error_type": None}


def failed_record(*, task: dict, case: str, trial_id: str, real: bool,
                  lifecycle: dict, error: Exception) -> dict:
    """把单题边界内异常转成 invalid；准备未完成时主耗时保持 N/A。"""
    outcome = lifecycle.get("outcome") or lifecycle.get("state") or {}
    usage = lifecycle.get("usage")
    if usage is None:
        usage = outcome.get("usage")
    context = outcome.get("root_context") or {}
    elapsed = lifecycle.get("duration_seconds")
    if elapsed is None and lifecycle.get("execution_started_at") is not None:
        elapsed = round(time.monotonic() - lifecycle["execution_started_at"], 3)
    return {"evaluation_contract": EVALUATION_CONTRACT,
            "trial_id": trial_id, "task_id": task["id"], "case": case,
            "variant": lifecycle.get("variant", "A"),
            "reminder": lifecycle.get("reminder"),
            "mode": "real" if real else "synthetic_offline", "run_outcome": "harness_invalid",
            "grader": {"status": "invalid", "reason": "trial_lifecycle_error", "error_type": type(error).__name__},
            "trial_validity": "harness_invalid", "grade_outcome": "invalid",
            "duration_seconds": elapsed,
            "tools": tool_metrics(outcome.get("events", []), trial_id),
            "logical_requests": (usage or {}).get("request_count"), "usage": usage,
            "usage_source": native._usage_source(usage), "estimated_cost_usd": None,
            "real_usage": usage if real else None, "trace_id": context.get("trace_id"),
            "agent_span_id": context.get("span_id"), "sdk": outcome,
            "execution_environment": lifecycle.get("execution_environment"),
            "failure_phase": lifecycle.get("phase"), "error_type": type(error).__name__}


def sdk_trial_id(item_result: object) -> str | None:
    """读取官方 ExperimentItemResult 中回调返回的 trial ID。"""
    output = getattr(item_result, "output", None)
    return output.get("trial_id") if isinstance(output, dict) else None


def reconcile_batch(planned_ids: list[str], items: list[dict], not_started: list[dict],
                    sdk_item_results: list[object], *, budgeted: bool) -> dict:
    """对照计划、单题记录和官方 SDK 返回项，拒绝未解释漏项。"""
    attempt_ids = [item.get("trial_id") for item in items]
    skipped_ids = [item.get("trial_id") for item in not_started]
    sdk_ids = [sdk_trial_id(item) for item in sdk_item_results]
    local_ids = attempt_ids + skipped_ids

    def duplicates(values: list[str | None]) -> list[str | None]:
        return sorted({value for value in values if values.count(value) > 1}, key=str)

    planned = set(planned_ids)
    accounted = set(local_ids)
    returned = {trial_id for trial_id in sdk_ids if trial_id is not None}
    invalid_skips = [item.get("trial_id") for item in not_started
                     if not budgeted or item.get("run_outcome") != "not_started"
                     or item.get("reason") not in BUDGET_STOP_REASONS]
    errors = {
        "missing_local": sorted(planned-accounted),
        "unexpected_local": sorted(accounted-planned),
        "missing_sdk": sorted(planned-returned),
        "unexpected_sdk": sorted(returned-planned),
        "sdk_without_trial_id": len(sdk_ids)-len(returned),
        "duplicate_planned": duplicates(planned_ids),
        "duplicate_local": duplicates(local_ids),
        "duplicate_sdk": duplicates(sdk_ids),
        "invalid_not_started": invalid_skips,
        "sdk_local_mismatch": sorted(accounted ^ returned),
    }
    return {"passed": not any(errors.values()), "planned": len(planned_ids),
            "attempted": len(items), "not_started": len(not_started),
            "planned_trial_ids": planned_ids, "attempted_trial_ids": attempt_ids,
            "not_started_trial_ids": skipped_ids, "sdk_trial_ids": sdk_ids, "errors": errors}


def refresh_counts(result: dict, planned: int, budget: object | None) -> None:
    """由回调统一累计用量并刷新尝试、invalid 与预算跳过计数。"""
    result["counts"] = summary(result["items"], planned, result["not_started"])
    if budget is not None:
        result["real_counts"] = result["counts"]
        unknown = budget.unknown_usage_trials or result.get("usage_accounting_errors")
        result["real_tokens"] = budget.used_tokens if not unknown else None
        result["real_cost_usd"] = budget.estimated_cost if not unknown else None


async def run_item(*, item: dict, tasks: list[dict], client: object, output: Path,
                   root: Path, budget: object | None, result: dict, planned: int,
                   variant: str = "A") -> dict:
    """官方 SDK 的单题边界：预算跳过显式记录，已启动异常返回 invalid。"""
    trial_id = item["metadata"]["trial_id"]
    task_id = item["metadata"]["task_id"]
    case = item["input"]["case"]
    real = budget is not None
    if budget and not budget.available():
        skipped = {"evaluation_contract": EVALUATION_CONTRACT,
                   "run_outcome": "not_started", "reason": budget.stop_reason,
                   "trial_id": trial_id, "task_id": task_id,
                   "variant": item["metadata"].get("variant", "A")}
        result["not_started"].append(skipped)
        refresh_counts(result, planned, budget)
        try:
            bugs.save(output / "summary.json", result)
        except Exception as error:
            result.setdefault("persistence_errors", []).append({"trial_id": trial_id,
                "phase": "budget_skip_summary_saving", "error_type": type(error).__name__})
        return skipped

    task = next(task for task in tasks if task["id"] == task_id)
    lifecycle = {"phase": "workspace_preparation", "started_at": time.monotonic(), "state": {}}
    result["items"].append(started_record(task=task, trial_id=trial_id, case=case, real=real, variant=variant))
    index = len(result["items"])-1
    try:
        value = await trial(task=task, case=case, trial_id=trial_id, client=client,
                            output=output, root=root, budget=budget, lifecycle=lifecycle,
                            variant=variant)
    except Exception as error:
        value = failed_record(task=task, case=case, trial_id=trial_id, real=real,
                              lifecycle=lifecycle, error=error)
    result["items"][index] = value
    if budget is not None:
        try:
            budget.record(value.get("usage"))
        except Exception as error:
            budget.stop_reason = "usage_accounting_error_after_trial"
            result.setdefault("usage_accounting_errors", []).append({"trial_id": trial_id,
                "error_type": type(error).__name__})
            value = {**value, "run_outcome": "harness_invalid", "trial_validity": "harness_invalid",
                     "grade_outcome": "invalid", "failure_phase": "usage_accounting",
                     "error_type": type(error).__name__,
                     "grader": {"status": "invalid", "reason": "usage_accounting_error", "error_type": type(error).__name__}}
            result["items"][index] = value
    refresh_counts(result, planned, budget)
    try:
        bugs.save(output / "summary.json", result)
    except Exception as error:
        result.setdefault("persistence_errors", []).append({"trial_id": trial_id,
            "phase": "batch_summary_saving", "error_type": type(error).__name__})
    return value


def write_report(result: dict, output: Path) -> None:
    """由 trial JSON 生成结果简表；准备失败耗时显示 N/A，模拟用量不算真实费用。"""
    lines = ["# 开源 bug 测评结果", "", f"模式：{result['mode']}；题本：{result['revision']}；变体：{result.get('variant', 'A')}；记录合同：{result['evaluation_contract']}。", "",
             "| Trial / 题目 | 变体 | 运行状态 | 独立验收 | 工具成功/分派（失败/未知） | 连续重复调用 | 端到端秒 | 逻辑请求 | 输入/输出 token（来源） | 费用估算 USD |",
             "| --- | --- | --- | --- | --- | ---: | ---: | ---: | --- | ---: |"]
    for item in result["items"]:
        tools, usage = item["tools"], item["usage"] or {}
        token = f"{usage.get('input_tokens', 'N/A')}/{usage.get('output_tokens', 'N/A')} ({item['usage_source']})"
        if item["mode"] != "real":
            token += " synthetic"
        cost = item["estimated_cost_usd"]
        duration = item["duration_seconds"] if item["duration_seconds"] is not None else "N/A"
        repeated = (item.get("reminder") or {}).get("repeated_call_count", "N/A")
        lines.append(f"| {item['trial_id']} / {item['task_id']} | {item.get('variant', 'A')} | {item['run_outcome']} | {item['grade_outcome']} | {tools['success']}/{tools['dispatched']} ({tools['failed']}/{tools['unknown']}) | {repeated} | {duration} | {item['logical_requests']} | {token} | {cost if cost is not None else 'N/A'} |")
    real_tokens, real_cost = result.get("real_tokens"), result.get("real_cost_usd")
    dispatched = sum(i["tools"]["dispatched"] for i in result["items"])
    succeeded = sum(i["tools"]["success"] for i in result["items"])
    failed = sum(i["tools"]["failed"] for i in result["items"])
    unknown = sum(i["tools"]["unknown"] for i in result["items"])
    lines.extend(["", "计数：`"+json.dumps(result.get("counts", {}), ensure_ascii=False)+"`。", "",
                  f"全部已启动 trial 的工具汇总：成功 {succeeded}/{dispatched}，失败 {failed}，未知 {unknown}；逐题耗时和请求见表（包括 invalid 的实际开销）。", "",
                  "真实模型计数：`"+json.dumps(result["real_counts"], ensure_ascii=False)+"`。真实 token/费用："+str(real_tokens if real_tokens is not None else "N/A")+" / "+str(real_cost if real_cost is not None else "N/A")+"。", "",
                  f"计划对账：{result.get('reconciliation', {}).get('passed', 'pending')}；批次计数完整：{result.get('batch_accounting_passed', False)}。预算停止原因：{(result.get('budget_summary') or {}).get('stop_reason') or '无'}。", "",
                  "工具正常返回不等于任务修好；存在未知终态时成功占分派比例只是下界。用量来自 RunResult；平台模型 span 是明细，不能相加。准备环境的耗时不包含在 trial 秒数。", "",
                  f"平台：[Experiment]({result.get('experiment_url', '')})；API 读回：{result.get('readback', {}).get('passed', 'pending')}。", ""])
    pair_summary = result.get("paired_analysis")
    if pair_summary is not None:
        lines.extend(["## 保留集 A/B 配对", "",
                      "| 题目 | A 结果 / reported tokens | B 结果 / reported tokens | 配对结局 |",
                      "| --- | --- | --- | --- |"])
        for pair in pair_summary["pairs"]:
            a, b = pair["A"], pair["B"]
            lines.append(f"| {pair['task_id']} | {a['outcome']} / {a['reported_tokens'] if a['reported_tokens'] is not None else 'N/A'} | {b['outcome']} / {b['reported_tokens'] if b['reported_tokens'] is not None else 'N/A'} | {pair['paired_outcome']} |")
        lines.extend(["", "配对完整性与四种结局：`"+json.dumps({key: value for key, value in pair_summary.items() if key != "pairs"}, ensure_ascii=False)+"`。",
                      "McNemar 为完整有效 pass/fail 配对上的精确双侧检验；它只描述这批固定题目中的不确定性，不代表普遍效果。", ""])
    (output / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")


def readback(result: dict, public: str, secret: str) -> dict:
    """从平台 Public API 读回新实验的逐题输出、独立分数和模型用量明细。"""
    if not result["items"]:
        return {"passed": True, "reason": "no_started_trials", "missing": [], "items": []}
    import httpx
    deadline = time.monotonic()+55
    records, missing = [], ["platform_not_visible"]
    with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as http:
        api = platform._api(public, secret, http)
        while True:
            if time.monotonic() >= deadline:
                return {"passed": False, "missing": missing, "items": records}
            entries = platform._pages(api.experiments.list_items, deadline, experiment_id=result["experiment_id"],
                fields="core,io,scores", from_start_time=datetime.fromisoformat(result["query_from"]))
            records, missing = [], []
            for local in result["items"]:
                matches = [i for i in entries if platform._object_io(i.output).get("trial_id") == local["trial_id"]]
                if len(matches) != 1 or platform._object_io(matches[0].output) != local:
                    missing.append(local["trial_id"]+":output")
                    continue
                item = matches[0]
                observations = platform._pages(api.observations.get_many, deadline, trace_id=item.trace_id, fields="core,basic,usage")
                models = [o for o in observations if o.type == "GENERATION"]
                tools = [o for o in observations if (o.name or "").startswith("tool:")]
                usage = local["usage"]
                if (local["logical_requests"] is not None and len(models) != local["logical_requests"]) or len(tools) != local["tools"]["dispatched"]:
                    missing.append(local["trial_id"]+":span_counts")
                if usage and sum((m.usage_details or {}).get("total", 0) for m in models) != usage["total_tokens"]:
                    missing.append(local["trial_id"]+":usage")
                scores = platform._pages(api.scores.get_many, deadline, trace_id=item.trace_id, fields="subject")
                actual = [s.value for s in scores if s.name == "repository_acceptance"]
                expected = [local["grade_outcome"]] if local["trial_validity"] == "valid" else []
                if actual != expected:
                    missing.append(local["trial_id"]+":acceptance_score")
                records.append({"trial_id": local["trial_id"], "item_id": item.id, "model_spans": len(models),
                                "tool_spans": len(tools), "repository_acceptance": actual})
            if not missing or time.monotonic() >= deadline:
                return {"passed": not missing, "missing": missing, "items": records}
            time.sleep(min(2, max(0, deadline-time.monotonic())))


def run(args: argparse.Namespace) -> int:
    """所有模型相关导入与凭据获取均在模式及预算校验之后发生。"""
    ready = json.loads(bugs.validation_path(args.root).read_text(encoding="utf-8"))
    if not ready.get("ready") or ready["revision"] != bugs.book()["revision"]:
        raise ValueError("Run deterministic validation for this taskbook before evaluation")
    real = args.mode == "real"
    tasks = select_tasks(bugs.book(), split=getattr(args, "split", None), task_ids=getattr(args, "task", None))
    variant = getattr(args, "variant", "A")
    paired_ab = bool(getattr(args, "paired_ab", False))
    reminder_seam = bool(getattr(args, "reminder_seam", False))
    if variant not in {"A", "B"}:
        raise ValueError("variant must be A or B")
    if paired_ab and (not real or args.split != "holdout" or args.task or args.n_per_task != 1):
        raise ValueError("--paired-ab requires real mode, the complete holdout split, and --n-per-task 1")
    if reminder_seam and (real or not getattr(args, "smoke", False)):
        raise ValueError("--reminder-seam is an offline --smoke case only")
    if not real and any(t.get("public_targets") for t in tasks):
        # 扩展题仅开放本次授权的单开发题接缝，不把旧五场景脚本套到保留集。
        if not getattr(args, "smoke", False) or len(tasks) != 1 or tasks[0].get("split") != "dev":
            raise ValueError("expanded offline requires --smoke and exactly one dev task")
    if getattr(args, "max_output_tokens_per_request", None) is None:
        args.max_output_tokens_per_request = bugs.book().get("max_output_tokens_per_request")
    if real and (getattr(args, 'smoke', False) or getattr(args, 'command_timeout_smoke', False)):
        raise ValueError('smoke is offline only')
    if real:
        if not args.authorize_real or not all([args.n_per_task, args.max_total_tokens, args.max_total_cost_usd, args.max_total_seconds]):
            raise ValueError("real requires explicit authorization, full batch count, token/cost/time budgets")
        _load_deepseek_key()
    else:
        # 自包含模拟凭据覆盖继承环境；不依赖旧探针或外部真实 key。
        os.environ["DEEPSEEK_API_KEY"] = "synthetic-real-bugs-only"
    os.environ["PYTHONUTF8"] = "1"
    native._safe_proxy_environment()
    native._clear_langfuse_provider_switch()
    native.MAX_TOOL_ITERATIONS = 40 if real else 4
    public, secret = platform._keys()
    from langfuse import Evaluation, Langfuse
    client = Langfuse(public_key=public, secret_key=secret, base_url=platform.BASE_URL, flush_at=512, flush_interval=10)
    if not client.auth_check():
        client.shutdown()
        raise RuntimeError("local Langfuse project is unavailable")
    output_root = getattr(args, "output_root", None) or args.root
    output_root.mkdir(parents=True, exist_ok=True)
    output = output_root / (args.mode+"-"+native._utc_id())
    output.mkdir()
    if real and paired_ab:
        cases = [(task, "real", scheduled_variant) for task, scheduled_variant in paired_ab_schedule(tasks)]
    elif real:
        cases = [(task, "real", variant) for task in tasks for _ in range(args.n_per_task)]
    elif reminder_seam:
        cases = [(tasks[0], "scripted_reminder", variant)]
    else:
        cases = [(tasks[0], case, variant) for case in ["scripted_repair", "test_tampering", "missing_material", "empty_response", "repaired_empty_response"]]
    if getattr(args, 'smoke', False):
        cases = cases[:1]
    if getattr(args, 'command_timeout_smoke', False):
        cases = [(tasks[0], 'command_timeout', variant)]
    budget = native._RealBudget(args=args, planned=len(cases)) if real else None
    name = "real-bugs-" + output.name
    planned = len(cases)
    result = {"experiment_id": name, "evaluation_contract": EVALUATION_CONTRACT,
              "query_from": (datetime.now(timezone.utc)-timedelta(minutes=1)).isoformat(),
              "revision": bugs.book()["revision"], "mode": args.mode, "variant": "paired-ab" if paired_ab else variant,
              "items": [], "not_started": [],
              "counts": summary([], planned, []), "real_counts": summary([], planned if real else 0, []),
              "real_tokens": None, "real_cost_usd": None}
    result["configuration"] = {"nanobot_commit": "130f4edefebdd6e0191fd9f97da930169912dce5",
        "provider": "native DeepSeek / OpenAI SDK Chat Completions streaming", "model": native.MODEL_ID,
        "temperature": 0, "reasoning_effort": "none", "max_tool_iterations": native.MAX_TOOL_ITERATIONS,
        "max_output_tokens_per_request": budget.request_output_cap if real else 4096,
        "task_image": tasks[0].get("image", bugs.book()["image"]) if len({t.get("image", bugs.book()["image"]) for t in tasks}) == 1 else "per_task",
        "test_timeout_seconds": bugs.book()["test_timeout_seconds"],
        "agent_isolation": "Windows SDK/controller; candidate-only Linux Docker task container; independent grader after cleanup",
        "execution_environment_version": ENVIRONMENT_VERSION, "agent_tools": list(TOOL_NAMES),
        "command_timeout_owner": "container worker after Popen", "docker_exec_wait_grace_seconds": 30,
        "task_cwd": "/work", "task_shell": "/bin/sh", "task_python": "3.8.20",
        "network": "none", "host_exec": False, "exec_session": False,
        "task_sources": [{k: t[k] for k in ("id", "repo", "base", "fixed")} for t in tasks],
        "taskbook": bugs.book()["revision"], "split": getattr(args, "split", None),
        "variant": "paired-ab" if paired_ab else variant,
        "reminder_version": REMINDER_VERSION,
        "variant_schedule": [{"task_id": task["id"], "variant": scheduled_variant}
                             for task, _, scheduled_variant in cases] if paired_ab else None,
        "task_environments": [{"id": t["id"], "image": t.get("image", bugs.book()["image"]), "python": t.get("python", "3.8.20"), "tmpfs_exec": t.get("tmpfs_exec", False), "test_timeout_seconds": t.get("test_timeout_seconds", bugs.book()["test_timeout_seconds"])} for t in tasks],
        "budget": ({**budget.configuration, "n_per_task": args.n_per_task} if real else None)}
    instrumentor = native._prepare_span_instrumentor(client)
    data = []
    for index, (task, case, case_variant) in enumerate(cases, 1):
        trial_id = f"{index:03d}-{task['id']}-{case_variant}" if paired_ab else f"{index:02d}-{case}"
        data.append({
            "input": {"task_id": task["id"], "prompt": task_prompt(task, output / "workspaces" / trial_id),
                      "case": case, "index": index},
            "metadata": {"trial_id": trial_id, "task_id": task["id"], "variant": case_variant},
        })

    async def task(*, item: dict, **_kwargs: object) -> dict:
        """官方 Experiment 串行调用，工作区与评分器归属同一 trial。"""
        return await run_item(item=item, tasks=tasks, client=client, output=output,
                              root=args.root, budget=budget, result=result, planned=planned,
                              variant=item["metadata"]["variant"])

    def evaluate(*, output: dict, **_kwargs: object) -> object:
        """只为有效 pass/fail 写 repository_acceptance；工具率和耗时留在 output。"""
        if output.get("trial_validity") != "valid":
            return None
        return Evaluation(name="repository_acceptance", value=output["grade_outcome"], data_type="CATEGORICAL")

    try:
        experiment = client.run_experiment(name="nanobot-real-open-source-bugs", run_name=name, experiment_id=name,
            description="真实开源题本；"+("付费模型" if real else "仅本机脚本联调"),
            data=data, task=task, evaluators=[evaluate], max_concurrency=1,
            metadata={"taskbook": bugs.book()["revision"], "mode": args.mode,
                      "variant": result["configuration"]["variant"],
                      "real_model_requests": None if real else 0})
        result["experiment_url"] = experiment.experiment_url
        result["reconciliation"] = reconcile_batch(
            [entry["metadata"]["trial_id"] for entry in data], result["items"], result["not_started"],
            experiment.item_results, budgeted=real)
        refresh_counts(result, planned, budget)
        result["batch_accounting_passed"] = (
            result["reconciliation"]["passed"] and result["counts"]["unaccounted"] == 0)
        if real:
            result["budget_summary"] = {**budget.configuration,
                                         "usage_total_tokens": budget.used_tokens,
                                         "estimated_cost_usd": round(budget.estimated_cost, 9),
                                         "stop_reason": budget.stop_reason,
                                         "not_started_count": len(result["not_started"]),
                                         "unknown_usage_trials": budget.unknown_usage_trials}
    finally:
        instrumentor.uninstrument()
        client.flush()
        client.shutdown()
        bugs.save(output / "summary.json", result)
    result["readback"] = readback(result, public, secret)
    if paired_ab:
        result["paired_analysis"] = paired_ab_summary(result)
    if not real:
        result["offline_contract_passed"] = (
            [i["grade_outcome"] for i in result["items"]] == ["pass", "fail", "invalid", "fail", "pass"]
            and not result["not_started"]
            and result["items"][0]["tools"]["success"] == 3
            and result["items"][1]["tools"] == {"dispatched": 2, "success": 1, "failed": 1, "unknown": 0, "success_rate": 0.5, "interpretation": "confirmed_dispatch_return_rate"}
            and all(i["run_outcome"] == "runtime_error" and i["sdk"]["stop_reason"] == "empty_final_response"
                    and i["sdk"]["synthetic_sse_requests"] < 10 for i in result["items"][3:5])
            and result["counts"]["N_attempt"] == 5 and result["counts"]["N_valid"] == 4
            and result["counts"]["N_invalid"] == 1 and result["counts"]["N_pass"] == 2
            and result["batch_accounting_passed"] and result["readback"]["passed"])
        if reminder_seam:
            item = result["items"][0]
            seam = item["sdk"].get("synthetic_reminder_seam") or {}
            reminder = item.get("reminder") or {}
            expected_ids = ["reminder-exec-1", "reminder-exec-2", "reminder-exec-3"]
            result["offline_contract_passed"] = (
                len(result["items"]) == 1 and item["run_outcome"] == "completed"
                and item["grade_outcome"] == "fail" and item["trial_validity"] == "valid"
                and item["tools"] == {"dispatched": 3, "success": 3, "failed": 0, "unknown": 0,
                                     "success_rate": 1.0, "interpretation": "confirmed_dispatch_return_rate"}
                and item["execution_environment"]["cleanup_confirmed"]
                and item["sdk"]["synthetic_sse_requests"] == 4
                and seam.get("passed") is True
                and seam.get("assistant_tool_call_ids") == expected_ids
                and seam.get("tool_message_ids") == expected_ids
                and [observation.get("tool_call_id") for observation in item["sdk"]["tool_observations"]] == expected_ids
                and reminder.get("enabled") is (variant == "B")
                and reminder.get("reminder_count") == int(variant == "B")
                and reminder.get("hook_attached") is (variant == "B")
                and reminder.get("repeated_call_count") == 2
                and (variant != "B" or (reminder.get("trigger_iteration") == 2
                     and reminder.get("trigger_tool_call_ids") == expected_ids))
                and result["batch_accounting_passed"] and result["readback"]["passed"])
        elif getattr(args, 'smoke', False):
            result['offline_contract_passed'] = (
                len(result['items']) == 1 and result['items'][0]['grade_outcome'] == 'pass'
                and result['items'][0]['run_outcome'] == 'completed'
                and result['items'][0]['tools']['success'] == 3
                and result['items'][0]['execution_environment']['cleanup_confirmed']
                and result['batch_accounting_passed'] and result['readback']['passed'])
        if getattr(args, 'command_timeout_smoke', False):
            item = result['items'][0]
            result['offline_contract_passed'] = (
                result['counts']['N_attempt'] == result['counts']['N_valid'] == 1
                and result['counts']['N_invalid'] == result['counts']['N_pass'] == 0
                and item['run_outcome'] == 'runtime_error' and item['grade_outcome'] == 'fail'
                and item['grader'] == {'status': 'valid', 'passed': False, 'reason': 'command_time_limit', 'tests': 'not_run'}
                and item['sdk']['stop_reason'] == 'completed' and not item['sdk']['cleanup_errors']
                and item['execution_environment']['command_started']
                and item['execution_environment']['cleanup_confirmed']
                and item['tools']['failed'] == item['tools']['dispatched'] == 1
                and item['sdk']['synthetic_sse_requests'] == 2
                and result['batch_accounting_passed'] and result['readback']['passed'])
    bugs.save(output / "summary.json", result)
    write_report(result, output)
    print(json.dumps({"summary": str(output / "summary.json"), "experiment_url": result.get("experiment_url"),
                      "readback": result["readback"]["passed"], "batch_accounting_passed": result.get("batch_accounting_passed"),
                      "counts": result.get("counts")}))
    return 0 if result["readback"]["passed"] and result["batch_accounting_passed"] and (real or result["offline_contract_passed"]) else 1


def select_tasks(taskbook: dict, *, split: str | None = None, task_ids: list[str] | None = None) -> list[dict]:
    """显式选择独立题本和split；拒绝未知题或误把holdout混入dev。"""
    tasks = [t for t in taskbook["tasks"] if split is None or t.get("split") == split]
    if task_ids:
        if not set(task_ids) <= {t["id"] for t in tasks}:
            raise ValueError("unknown task or task outside selected split")
        tasks = [t for t in tasks if t["id"] in task_ids]
    if not tasks:
        raise ValueError("empty task selection")
    return tasks


def preview(args: argparse.Namespace) -> dict:
    """纯配置预览：不访问凭据，不初始化provider/SDK，不要求先启动实验。"""
    taskbook = bugs.book()
    tasks = select_tasks(taskbook, split=args.split, task_ids=args.task)
    paired_ab = bool(getattr(args, "paired_ab", False))
    if paired_ab and (args.split != "holdout" or args.task or args.n_per_task not in {0, 1}):
        raise ValueError("--paired-ab preview requires the complete holdout split and --n-per-task 1")
    count = 1 if paired_ab else args.n_per_task or 3
    cli_cap = getattr(args, "max_output_tokens_per_request", None)
    taskbook_cap = taskbook.get("max_output_tokens_per_request")
    resolved_cap = cli_cap if cli_cap is not None else taskbook_cap
    max_tokens = getattr(args, "max_total_tokens", None)
    max_cost = getattr(args, "max_total_cost_usd", None)
    max_seconds = getattr(args, "max_total_seconds", None)
    schedule = paired_ab_schedule(tasks) if paired_ab else [(task, getattr(args, "variant", "A"))
                                                              for task in tasks for _ in range(count)]
    # 与run一致，先应用CLI和题本默认值，再让共享函数仅为缺省值推导cap。
    budget_args = argparse.Namespace(**vars(args))
    budget_args.max_output_tokens_per_request = resolved_cap
    budget_configuration = native._real_budget_configuration(
        budget_args, planned=len(schedule), max_tool_iterations=40,
    )
    cap = budget_configuration["per_request_output_cap"]
    return {"mode": "preview_only", "taskbook": taskbook["revision"], "split": args.split,
            "task_ids": [t["id"] for t in tasks], "n_per_task": count, "planned_trials": len(schedule),
            "variant": "paired-ab" if paired_ab else getattr(args, "variant", "A"),
            "variant_schedule": [{"task_id": task["id"], "variant": variant} for task, variant in schedule]
            if paired_ab else None,
            "reminder_version": REMINDER_VERSION,
            "max_output_tokens_per_request": cap, "model": native.MODEL_ID, "temperature": 0,
            "reasoning_effort": "none", "max_tool_iterations": 40,
            "budget_configuration": budget_configuration,
            "pending_authorization_budget": {"max_total_tokens": max_tokens, "max_total_cost_usd": max_cost,
                                             "max_total_seconds": max_seconds},
            "real_model_calls": 0, "authorization_granted": False}


def main() -> int:
    """offline 为默认安全联调；real 不会在导入、help、prepare 或 WebUI 中触发。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["plan", "offline", "real"])
    parser.add_argument("--root", type=Path, default=bugs.ROOT)
    parser.add_argument("--output-root", type=Path, help="输出证据目录；默认与任务材料根目录相同")
    parser.add_argument("--smoke", action="store_true", help="仅运行一题 scripted 修复、公开测试与独立评分，禁止用于 real")
    parser.add_argument('--command-timeout-smoke', action='store_true', help='仅验证执行层命令时限的有效失败及平台分数，禁止用于 real')
    parser.add_argument("--authorize-real", action="store_true")
    parser.add_argument("--n-per-task", type=native._positive_int, default=0)
    parser.add_argument("--max-total-tokens", type=native._positive_int)
    parser.add_argument("--max-total-cost-usd", type=native._positive_float)
    parser.add_argument("--max-total-seconds", type=native._positive_float)
    parser.add_argument("--taskbook", type=Path, default=bugs.BOOK)
    parser.add_argument("--split", choices=["dev", "holdout"])
    parser.add_argument("--task", action="append", help="可重复选择题目；与split取交集，未知或跨split选择拒绝")
    parser.add_argument("--variant", choices=["A", "B"], default="A", help="A为原行为，B启用一次无进展重复调用提醒")
    parser.add_argument("--paired-ab", action="store_true", help="real holdout 专用：按题本顺序交替AB/BA各跑一次")
    parser.add_argument("--reminder-seam", action="store_true", help="离线 smoke 专用：用三次相同exec检查提醒与消息回灌")
    parser.add_argument("--max-output-tokens-per-request", type=native._positive_int, help="固定每请求输出cap；不改总预算的trial间停止语义")
    args = parser.parse_args()
    bugs.BOOK = args.taskbook
    if args.mode == "plan":
        print(json.dumps(preview(args), ensure_ascii=False, indent=2))
        return 0
    select_tasks(bugs.book(), split=args.split, task_ids=args.task)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
