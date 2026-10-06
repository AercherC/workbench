"""覆盖能力评测对 Bash 已观测工作区变更的行为指标。"""

from __future__ import annotations

from pathlib import Path

from evals.coding_capability_v1.behavior_diagnostics import (
    _behavior_diagnostics as _behavior_diagnostics_implementation,
)
from evals.coding_capability_v1.runner import _behavior_diagnostics
from evals.kama_eval.trace_schema import normalize_events


# 功能：验证最终 workspace diff 计数覆盖结构化编辑且 Bash 缓存不污染变更指标
# 设计：轨迹保留失败 Bash 原始快照，指标与最终补丁共用测试产物过滤规则
def test_behavior_diagnostics_separates_final_diff_from_bash_observations(
    tmp_path: Path,
) -> None:
    assert _behavior_diagnostics is _behavior_diagnostics_implementation
    events = [
        {
            "type": "tool.call_started",
            "run_id": "r1",
            "tool_use_id": "write-1",
            "tool_name": "write_file",
            "params": {"path": "source.py", "content": "value = 1"},
        },
        {
            "type": "tool.call_finished",
            "run_id": "r1",
            "tool_use_id": "write-1",
            "tool_name": "write_file",
        },
        {
            "type": "tool.call_started",
            "run_id": "r1",
            "tool_use_id": "edit-1",
            "tool_name": "edit",
            "params": {"path": "click/types.py", "old": "str", "new": "text"},
        },
        {
            "type": "tool.call_finished",
            "run_id": "r1",
            "tool_use_id": "edit-1",
            "tool_name": "edit",
        },
        {
            "type": "tool.call_started",
            "run_id": "r1",
            "tool_use_id": "diag-1",
            "tool_name": "bash",
            "params": {"command": "read-only check"},
        },
        {
            "type": "tool.call_finished",
            "run_id": "r1",
            "tool_use_id": "diag-1",
            "tool_name": "bash",
            "exit_code": 0,
            "workspace_changes": [".eval_execution_diagnostics.jsonl"],
        },
        {
            "type": "tool.call_started",
            "run_id": "r1",
            "tool_use_id": "copy-1",
            "tool_name": "bash",
            "params": {"command": "cp source.py copied.py && pytest -q"},
        },
        {
            "type": "tool.call_failed",
            "run_id": "r1",
            "tool_use_id": "copy-1",
            "tool_name": "bash",
            "exit_code": 7,
            "workspace_changes": [
                "copied.py",
                "generated.py",
                ".pytest_cache/v/cache/nodeids",
                "__pycache__/helper.pyc",
            ],
            "error_class": "runtime_error",
            "error_message": "tests failed",
        },
        {
            "type": "tool.call_started",
            "run_id": "r1",
            "tool_use_id": "test-1",
            "tool_name": "bash",
            "params": {"command": "pytest -q"},
        },
        {
            "type": "tool.call_finished",
            "run_id": "r1",
            "tool_use_id": "test-1",
            "tool_name": "bash",
            "exit_code": 0,
            "workspace_changes": [],
        },
    ]
    trace = normalize_events(events)
    trace_path = tmp_path / "trace.jsonl"
    trace_path.write_text(
        "\n".join(record.model_dump_json() for record in trace), encoding="utf-8"
    )

    final_changes = {
        "changed": ["click/core.py"],
        "added": ["click/types.py"],
        "removed": [],
    }
    result = _behavior_diagnostics([trace_path], {}, final_changes)
    assert result["mutation_calls"] == 3
    assert result["observed_shell_mutation_calls"] == 1
    assert result["workspace_changed_file_count"] == 2
    assert result["workspace_change_count_semantics"] == "final_agent_workspace_diff_v1"
    assert result["bash_observed_changed_file_count"] == 2
    assert result["verification_calls"] == 2
    assert result["successful_verification_calls"] == 1
    assert result["verified_after_last_mutation"] is True
    assert result["mutation_to_first_successful_verify_trace_record_delta"] > 0
    assert "mutation_to_first_verify_steps" not in result

