"""从 normalized trace 与最终工作区差异计算行为诊断。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from evals.kama_eval.trace_analyzer import is_structured_write_tool
from evals.kama_eval.trace_schema import TraceRecord
from evals.kama_eval.workspace_diff import is_evaluator_generated_path


# 读取 normalized trace，并保留坏行跳过的兼容行为。
def _load_trace(path: Path) -> list[TraceRecord]:
    """读取 normalized trace；坏行跳过，诊断缺失不影响 outcome grader。"""
    records: list[TraceRecord] = []
    if not path.is_file():
        return records
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            records.append(TraceRecord.model_validate_json(line))
        except ValueError:
            continue
    return records


# 汇总 final diff、Bash 观测与验证关系；间隔字段采用 trace record 位置差，且不参与 reward。
def _behavior_diagnostics(
    paths: list[Path],
    base: dict[str, Any],
    final_workspace_changes: dict[str, list[str]],
) -> dict[str, Any]:
    """仅从 trace 已有事实计算 Phase 7B 行为诊断，不参与 reward。"""
    records = [record for path in paths for record in _load_trace(path)]
    called = [
        (index, record) for index, record in enumerate(records) if record.type == "tool.called"
    ]
    call_indexes = {
        str(record.extra.get("tool_use_id")): index
        for index, record in called
        if record.extra.get("tool_use_id")
    }
    mutation_indexes = {
        index for index, record in called if is_structured_write_tool(record.tool or "")
    }
    observed_shell_changes: set[str] = set()
    observed_shell_calls = 0
    for index, record in enumerate(records):
        changes = record.extra.get("workspace_changes")
        if record.type not in {"tool.finished", "tool.failed"} or record.tool != "bash":
            continue
        if not isinstance(changes, list):
            continue
        # Bash 保留原始快照事实；诊断指标使用与最终 diff 相同的排除分类。
        observed_changes = [
            path
            for path in changes
            if isinstance(path, str)
            and not is_evaluator_generated_path(path)
        ]
        if not observed_changes:
            continue
        observed_shell_calls += 1
        observed_shell_changes.update(observed_changes)
        tool_use_id = str(record.extra.get("tool_use_id") or "")
        mutation_indexes.add(call_indexes.get(tool_use_id, index))
    final_changed_files = {
        path
        for category in ("changed", "added", "removed")
        for path in final_workspace_changes.get(category, [])
        if not is_evaluator_generated_path(path)
    }
    mutations = sorted(mutation_indexes)
    verifies = [
        index
        for index, record in enumerate(records)
        if record.type == "test.finished" and record.success is True
    ]
    first_mutation = min(mutations) if mutations else None
    last_mutation = max(mutations) if mutations else None
    verified_after_mutation = (
        any(verify > first_mutation for verify in verifies) if first_mutation is not None else None
    )
    verified_after_last = (
        any(verify > last_mutation for verify in verifies) if last_mutation is not None else None
    )
    first_later_verify = (
        min((verify for verify in verifies if verify > first_mutation), default=None)
        if first_mutation is not None
        else None
    )
    cycles = 0
    pending_mutation = False
    for index, record in enumerate(records):
        if index in mutation_indexes:
            pending_mutation = True
        elif index in verifies and pending_mutation:
            cycles += 1
            pending_mutation = False
    path_errors = sum(
        1
        for record in records
        if record.type == "tool.failed"
        and any(
            marker in str(record.extra.get("error_message", "")).lower()
            for marker in ("no such file", "not found", "cannot find", "path")
        )
    )
    repeated = 0
    previous: tuple[str | None, str | None, tuple[str, ...]] | None = None
    for _, record in called:
        signature = (
            record.tool,
            record.action,
            tuple(record.extra.get("params_keys", [])),
        )
        if signature == previous:
            repeated += 1
        previous = signature
    return {
        **base,
        "tool_calls": len(called),
        "read_search_calls": sum(record.action == "exploring" for _, record in called),
        "mutation_calls": len(mutations),
        "workspace_changed_file_count": len(final_changed_files),
        "workspace_change_count_semantics": "final_agent_workspace_diff_v1",
        "bash_observed_changed_file_count": len(observed_shell_changes),
        "observed_shell_mutation_calls": observed_shell_calls,
        "verification_calls": sum(record.type == "test.finished" for record in records),
        "successful_verification_calls": len(verifies),
        "tool_failure_count": sum(record.type == "tool.failed" for record in records),
        "path_error_count": path_errors,
        "plan_create_count": sum(record.type == "plan.created" for record in records),
        "plan_update_count": sum(record.type == "plan.updated" for record in records),
        "verified_after_mutation": verified_after_mutation,
        "verified_after_last_mutation": verified_after_last,
        "mutation_to_first_successful_verify_trace_record_delta": (
            first_later_verify - first_mutation
            if first_mutation is not None and first_later_verify is not None
            else None
        ),
        "edit_verify_cycles": cycles,
        "mutation_without_later_verify": sum(
            not any(verify > mutation for verify in verifies) for mutation in mutations
        ),
        "verification_before_first_mutation": (
            any(verify < first_mutation for verify in verifies)
            if first_mutation is not None
            else bool(verifies)
        ),
        "mutation_evidence_note": (
            "workspace_changed_file_count counts distinct changed/added/removed paths in the "
            "final workspace diff; bash_observed_changed_file_count counts distinct paths "
            "reported by Bash snapshots; mutation_calls combines structured writes and Bash "
            "calls with observed non-evaluator workspace changes; "
            "mutation_to_first_successful_verify_trace_record_delta is a trace-record position "
            "difference, not an agent-step count; legacy traces without workspace_changes cannot "
            "expose Bash mutations"
        ),
        "repeated_same_action_count": repeated,
    }
