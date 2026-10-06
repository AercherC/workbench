"""只读复核 Phase 7B 六条轨迹的首次修改边界与用量。"""

from __future__ import annotations

import collections
import hashlib
import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
TRIALS = (
    ("HC02", "phase7b-r6-hc-v2-protocol-v3-HC02-20260927"),
    ("HC04", "phase7b-r6-hc-v2"),
    ("HC07", "phase7b-r6-hc-v2"),
    ("HC01", "phase7b-r6-hc-v2-protocol-v2"),
    ("HC06", "phase7b-r6-hc-v2-protocol-v2"),
    ("HC10", "phase7b-r6-hc-v2-protocol-v2"),
)
USAGE_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)
TERMINAL_TOOL_EVENTS = {"tool.call_finished", "tool.call_failed"}
MUTATION_TOOLS = {"edit", "write_file"}


# 读取固定审计范围内的 JSON 文件，不跟随结果中任意路径。
def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


# 汇总已完成模型响应的四类 token，含缓存总量为四项之和。
def _usage_totals(rows: list[dict[str, Any]]) -> dict[str, int]:
    usage = [row for row in rows if row.get("type") == "llm.usage"]
    totals = {field: sum(int(row.get(field, 0) or 0) for row in usage) for field in USAGE_FIELDS}
    totals["responses"] = len(usage)
    totals["total_including_cache"] = sum(totals[field] for field in USAGE_FIELDS)
    return totals


# 从原始事件中定位调用结果，不读取或输出工具命令和输出正文。
def _terminal_for(
    events: list[dict[str, Any]], start_index: int, tool_use_id: str
) -> tuple[int, dict[str, Any]] | None:
    for index, row in enumerate(events[start_index + 1 :], start_index + 1):
        if row.get("tool_use_id") == tool_use_id and row.get("type") in TERMINAL_TOOL_EVENTS:
            return index, row
    return None


# 复核一个 trial 的轨迹、结果清单与补丁元数据。
def _inspect_trial(case_id: str, batch_id: str) -> dict[str, Any]:
    trial_root = ROOT / "eval_output" / batch_id / case_id / case_id / "trial-1"
    event_paths = sorted((trial_root / "runs").glob("*/events.jsonl"))
    if len(event_paths) != 1:
        raise RuntimeError(f"{case_id}: expected one raw runs/*/events.jsonl, got {len(event_paths)}")
    event_path = event_paths[0]
    raw_bytes = event_path.read_bytes()
    events = [json.loads(line) for line in raw_bytes.decode("utf-8").splitlines()]

    first_edit_index = next(
        (
            index
            for index, row in enumerate(events)
            if row.get("type") == "tool.call_started"
            and row.get("tool_name") in MUTATION_TOOLS
        ),
        None,
    )
    if first_edit_index is None:
        raise RuntimeError(f"{case_id}: no edit/write_file boundary found")
    first_edit = events[first_edit_index]

    step = 0
    pre_edit_calls: list[dict[str, Any]] = []
    all_call_starts = [
        (index, row)
        for index, row in enumerate(events)
        if row.get("type") == "tool.call_started"
    ]
    for index, row in enumerate(events[:first_edit_index]):
        if row.get("type") == "step.started":
            step = int(row.get("step", step))
        if row.get("type") != "tool.call_started":
            continue
        terminal_pair = _terminal_for(events, index, str(row.get("tool_use_id", "")))
        terminal_index, terminal = terminal_pair if terminal_pair else (None, None)
        pre_edit_calls.append(
            {
                "call_index": len(pre_edit_calls) + 1,
                "event_line": index + 1,
                "step": step,
                "tool": row.get("tool_name"),
                "completion_event": terminal.get("type") if terminal else "missing",
                "completion_event_line": (
                    terminal_index + 1 if terminal_index is not None else None
                ),
                "exit_code": terminal.get("exit_code") if terminal else None,
            }
        )

    pre_edit_names = collections.Counter(call["tool"] for call in pre_edit_calls)
    pre_edit_failures = [
        call for call in pre_edit_calls if call["completion_event"] == "tool.call_failed"
    ]
    usage_before_edit = _usage_totals(events[:first_edit_index])
    full_usage = _usage_totals(events)

    trial_manifest = _read_json(trial_root / "trial_manifest.json")
    runtime_manifest = _read_json(trial_root / "manifest.json")
    result = _read_json(trial_root / "result.json")
    batch_manifest = _read_json(ROOT / "eval_output" / batch_id / "budgeted_batch_manifest.json")
    batch_entry = next(
        (row for row in batch_manifest.get("trials", []) if row.get("case_id") == case_id),
        {},
    )
    batch_usage = batch_entry.get("usage", {})
    metrics = result.get("metrics", {})

    patch_lines = (trial_root / "patch.diff").read_text(
        encoding="utf-8", errors="replace"
    ).splitlines()
    changed_paths = [
        line[6:]
        for line in patch_lines
        if line.startswith("+++ b/")
    ]
    insertions = sum(
        1 for line in patch_lines if line.startswith("+") and not line.startswith("+++")
    )
    deletions = sum(
        1 for line in patch_lines if line.startswith("-") and not line.startswith("---")
    )

    return {
        "case_id": case_id,
        "batch_id": batch_id,
        "raw_events_path": event_path.relative_to(ROOT).as_posix(),
        "raw_events_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "raw_event_lines": len(events),
        "first_edit_boundary": {
            "event_line": first_edit_index + 1,
            "step": next(
                (
                    int(row.get("step", 0))
                    for row in reversed(events[: first_edit_index + 1])
                    if row.get("type") == "step.started"
                ),
                0,
            ),
            "tool": first_edit.get("tool_name"),
            "target_path": (first_edit.get("params") or {}).get("path"),
        },
        "pre_edit": {
            "completed_model_responses": usage_before_edit["responses"],
            "tokens": usage_before_edit,
            "tool_call_count": len(pre_edit_calls),
            "tool_counts": dict(sorted(pre_edit_names.items())),
            "failed_tool_call_count": len(pre_edit_failures),
            "failed_tool_calls": pre_edit_failures,
            "tool_calls": pre_edit_calls,
        },
        "full_run_event_usage": full_usage,
        "batch": {
            "status": batch_manifest.get("status"),
            "protocol_version": batch_manifest.get("protocol_version"),
            "evaluation_protocol_hash": batch_manifest.get("evaluation_protocol_hash"),
            "runtime_baseline_hash": batch_manifest.get("runtime_baseline_hash"),
            "usage": batch_usage,
        },
        "trial": {
            "case_hash": trial_manifest.get("case_hash"),
            "evaluation_protocol_hash": trial_manifest.get("evaluation_protocol_hash"),
            "runtime_baseline_hash": trial_manifest.get("runtime_baseline_hash"),
            "model_budget_policy": trial_manifest.get("model_budget_policy"),
            "execution_outcome": runtime_manifest.get("execution_outcome"),
            "score_status": result.get("score_status"),
            "score_reason": result.get("score_reason"),
            "classification": result.get("classification"),
            "result_metrics": {
                key: metrics.get(key)
                for key in (
                    "steps",
                    "tool_calls",
                    "tool_failed",
                    "input_tokens",
                    "output_tokens",
                    "cache_read_tokens",
                    "elapsed_seconds",
                )
            },
        },
        "patch": {
            "changed_paths": changed_paths,
            "insertions": insertions,
            "deletions": deletions,
        },
        "cross_checks": {
            "event_total_matches_batch_manifest": (
                full_usage["total_including_cache"]
                == batch_usage.get("total_tokens_including_cache")
            ),
            "event_responses_match_batch_manifest": (
                full_usage["responses"] == batch_usage.get("provider_response_count")
            ),
            "event_input_matches_result": (
                full_usage["input_tokens"] == metrics.get("input_tokens")
            ),
            "event_output_matches_result": (
                full_usage["output_tokens"] == metrics.get("output_tokens")
            ),
            "event_cache_read_matches_result": (
                full_usage["cache_read_input_tokens"] == metrics.get("cache_read_tokens")
            ),
        },
    }


# 输出固定六条轨迹的可复核索引与聚合核对值。
def main() -> None:
    report = {
        "read_scope": (
            "Only the six fixed trial events.jsonl files, their batch/trial manifests, "
            "result.json, and patch.diff files are read; command/output bodies are omitted."
        ),
        "trials": [_inspect_trial(case_id, batch_id) for case_id, batch_id in TRIALS],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
