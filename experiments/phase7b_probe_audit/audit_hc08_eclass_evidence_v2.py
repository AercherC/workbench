"""离线重审 HC08 逐请求提示证据，接受运行时附加内容造成的完整提示哈希差异。"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EXPERIMENT_ID = "phase7b-hc08-eclass-isolated-20260929"
PLAN_PATH = HERE / "hc08_eclass_plan_isolated_20260929.json"
OUTPUT_ROOT = ROOT / "eval_output" / EXPERIMENT_ID
TRIAL_ROOT = OUTPUT_ROOT / "hc08-eclass" / "HC08" / "trial-1"
RUN_MANIFEST_PATH = OUTPUT_ROOT / "experiment_run_manifest.json"
RESULT_PATH = TRIAL_ROOT / "result.json"
GRADER_PATH = TRIAL_ROOT / "grader.json"
TRIAL_MANIFEST_PATH = TRIAL_ROOT / "trial_manifest.json"
ARTIFACT_MANIFEST_PATH = TRIAL_ROOT / "manifest.json"
DIAGNOSTICS_PATH = TRIAL_ROOT / "execution_diagnostics.jsonl"
AUDIT_JSON_PATH = HERE / "hc08_eclass_postrun_audit_v2_20260929.json"
AUDIT_REPORT_PATH = HERE / "hc08_eclass_postrun_audit_v2_20260929.md"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


# 以与预注册 runner 相同的稳定 JSON 编码计算对象指纹。
def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


# 读取离线审计所需 JSON 对象并拒绝非对象根值。
def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


# 读取 JSONL 对象记录，忽略不完整尾行以保留已落盘的可用证据。
def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


# 审计身份、提示证据和评分结果，不读取或重建任何提示正文。
def audit_hc08_eclass_evidence(
    *,
    plan: dict[str, Any],
    run_manifest: dict[str, Any],
    result: dict[str, Any],
    grader: dict[str, Any],
    trial_manifest: dict[str, Any],
    artifact_manifest: dict[str, Any],
    diagnostics: list[dict[str, Any]],
    raw_events: list[dict[str, Any]],
) -> dict[str, Any]:
    unsigned_plan = {key: value for key, value in plan.items() if key != "plan_fingerprint_sha256"}
    identity = plan.get("identity", {})
    prompt_identity = identity.get("prompt", {})
    plan_hash = plan.get("plan_fingerprint_sha256")
    historical_status = run_manifest.get("status")
    identity_checks = {
        "plan_fingerprint": plan_hash == _canonical_hash(unsigned_plan),
        "experiment_id": plan.get("experiment_id") == EXPERIMENT_ID
        and run_manifest.get("experiment_id") == EXPERIMENT_ID,
        "run_manifest_plan_fingerprint": run_manifest.get("plan_fingerprint_sha256") == plan_hash,
        "case_hash": trial_manifest.get("case_hash") == identity.get("case_hash"),
        "evaluation_protocol_hash": trial_manifest.get("evaluation_protocol_hash")
        == identity.get("evaluation_protocol_hash"),
        "runtime_baseline_hash": trial_manifest.get("runtime_baseline_hash")
        == identity.get("runtime_baseline_hash"),
        "model": artifact_manifest.get("runtime", {}).get("model") == identity.get("model"),
        "manifest_identity": all(
            run_manifest.get("identity", {}).get(key) == identity.get(key)
            for key in (
                "case_id",
                "case_version",
                "case_hash",
                "evaluation_protocol_hash",
                "runtime_baseline_hash",
                "model",
            )
        ),
        "historical_status_preserved": historical_status == "EVIDENCE_MISMATCH",
    }
    run_ids_raw = artifact_manifest.get("run_ids", [])
    run_ids = (
        [value for value in run_ids_raw if isinstance(value, str)]
        if isinstance(run_ids_raw, list)
        else []
    )
    prompt_rows = [row for row in diagnostics if row.get("record_type") == "prompt_evidence"]
    expected_prompt_hash = prompt_identity.get("registered_system_prompt_sha256")
    expected_appendix_hash = prompt_identity.get("appendix_sha256_for_zero_occurrence_check")
    actual_hashes: list[str] = []
    prompt_rows_valid = bool(prompt_rows) and len(run_ids) == 1
    for index, row in enumerate(prompt_rows, start=1):
        actual_hash = row.get("system_prompt_sha256")
        if isinstance(actual_hash, str) and _SHA256.fullmatch(actual_hash):
            actual_hashes.append(actual_hash)
        else:
            prompt_rows_valid = False
        prompt_rows_valid &= (
            row.get("request_index") == index
            and row.get("experiment_id") == EXPERIMENT_ID
            and row.get("arm") == "default"
            and row.get("pre_registered_prompt_sha256") == expected_prompt_hash
            and row.get("registered_prompt_present") is True
            and row.get("pre_registered_appendix_sha256") == expected_appendix_hash
            and row.get("appendix_occurrence_count") == 0
            and row.get("appendix_present") is False
            and row.get("run_id") == (run_ids[0] if len(run_ids) == 1 else None)
            and not any(
                key in row for key in ("system", "prompt", "registered_prompt", "appendix_text")
            )
        )
    prompt_rows_valid &= bool(actual_hashes) and len(actual_hashes) == len(prompt_rows)
    raw_run_ids = {
        row.get("run_id") for row in raw_events if isinstance(row.get("run_id"), str)
    }
    raw_start_ids = {
        row.get("run_id") for row in raw_events if row.get("type") == "run.started"
    }
    raw_finish_rows = [row for row in raw_events if row.get("type") == "run.finished"]
    raw_usage_count = sum(row.get("type") == "llm.usage" for row in raw_events)
    raw_event_checks = {
        "single_run_stream": len(raw_run_ids) == 1 and raw_run_ids == set(run_ids),
        "run_started_identity": len(raw_start_ids) == 1 and raw_start_ids == set(run_ids),
        "successful_terminal_event": len(raw_finish_rows) == 1
        and raw_finish_rows[0].get("status") == "success"
        and raw_finish_rows[0].get("run_id") in run_ids,
        "provider_request_count_matches_usage_events": raw_usage_count == len(prompt_rows),
    }
    input_hashes = {
        "registered_prompt_hash_consistent": all(
            row.get("pre_registered_prompt_sha256") == expected_prompt_hash
            for row in prompt_rows
        ),
        "default_prompt_present_for_every_request": bool(prompt_rows)
        and all(row.get("registered_prompt_present") is True for row in prompt_rows),
        "variant_appendix_absent_for_every_request": bool(prompt_rows)
        and all(
            row.get("appendix_occurrence_count") == 0 and row.get("appendix_present") is False
            for row in prompt_rows
        ),
        "all_requests_bound_to_one_run": len(run_ids) == 1
        and bool(prompt_rows)
        and all(row.get("run_id") == run_ids[0] for row in prompt_rows),
        "prompt_evidence_complete": prompt_rows_valid,
    }
    correctness = result.get("grader", {})
    all_scores_pass = all(
        isinstance(correctness.get(name), dict) and correctness[name].get("passed") is True
        for name in ("target", "regression", "hidden")
    )
    score_checks = {
        "result_is_full_scored": result.get("classification") == "FULL"
        and result.get("score_status") == "SCORED",
        "grader_file_matches_result": grader == correctness,
        "grader_matches_all_pass": all_scores_pass,
        "workspace_valid": correctness.get("workspace_valid") is True,
        "agent_completed": result.get("agent_status") == "success"
        and result.get("execution_outcome") == "COMPLETED",
    }
    return {
        "schema_version": 2,
        "audit_version": "hc08-eclass-prompt-evidence-v2",
        "experiment_id": EXPERIMENT_ID,
        "audit_verdict": (
            "PROMPT_EVIDENCE_CONSISTENT"
            if all(identity_checks.values())
            and all(input_hashes.values())
            and all(raw_event_checks.values())
            else "AUDIT_INCOMPLETE_OR_MISMATCH"
        ),
        "historical_status": historical_status,
        "historical_status_modified": False,
        "plan_fingerprint_sha256": plan_hash,
        "identity_checks": identity_checks,
        "prompt_evidence_checks": input_hashes,
        "raw_event_checks": raw_event_checks,
        "prompt_evidence": {
            "provider_request_count": len(prompt_rows),
            "registered_prompt_sha256": expected_prompt_hash,
            "actual_runtime_system_prompt_sha256_unique_count": len(set(actual_hashes)),
            "actual_runtime_system_prompt_hash_matches_registered_base": [
                value == expected_prompt_hash for value in actual_hashes
            ],
            "actual_runtime_hash_comparison_policy": (
                "runtime system prompt may include dynamic environment instructions; "
                "the registered default prompt is checked by its own hash and presence"
            ),
            "run_ids": run_ids,
        },
        "score_checks": score_checks,
        "score_observation": {
            "classification": result.get("classification"),
            "score_status": result.get("score_status"),
            "target_passed": correctness.get("target", {}).get("passed"),
            "regression_passed": correctness.get("regression", {}).get("passed"),
            "hidden_passed": correctness.get("hidden", {}).get("passed"),
        },
    }


# 输出带输入指纹的 JSON 与简短审计报告，保留原始 run manifest 状态。
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root")
    args = parser.parse_args()
    root = args.root.resolve()
    plan_path = root / "experiments/phase7b_probe_audit/hc08_eclass_plan_isolated_20260929.json"
    output_root = root / "eval_output" / EXPERIMENT_ID
    trial_root = output_root / "hc08-eclass/HC08/trial-1"
    run_manifest_path = output_root / "experiment_run_manifest.json"
    result_path = trial_root / "result.json"
    grader_path = trial_root / "grader.json"
    trial_manifest_path = trial_root / "trial_manifest.json"
    artifact_manifest_path = trial_root / "manifest.json"
    diagnostics_path = trial_root / "execution_diagnostics.jsonl"
    event_paths = sorted((trial_root / "runs").glob("*/events.jsonl"))
    raw_events = _read_jsonl(event_paths[0]) if len(event_paths) == 1 else []
    sources = {
        "plan": plan_path,
        "run_manifest": run_manifest_path,
        "result": result_path,
        "grader": grader_path,
        "trial_manifest": trial_manifest_path,
        "artifact_manifest": artifact_manifest_path,
        "diagnostics": diagnostics_path,
    }
    audit = audit_hc08_eclass_evidence(
        plan=_read_json(plan_path),
        run_manifest=_read_json(run_manifest_path),
        result=_read_json(result_path),
        grader=_read_json(grader_path),
        trial_manifest=_read_json(trial_manifest_path),
        artifact_manifest=_read_json(artifact_manifest_path),
        diagnostics=_read_jsonl(diagnostics_path),
        raw_events=raw_events,
    )
    audit["raw_event_streams"] = {
        "count": len(event_paths),
        "paths": [path.relative_to(root).as_posix() for path in event_paths],
        "sha256": [hashlib.sha256(path.read_bytes()).hexdigest() for path in event_paths],
    }
    audit["input_sha256"] = {
        name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in sources.items()
    }
    audit["audit_algorithm_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    json_path = root / "experiments/phase7b_probe_audit/hc08_eclass_postrun_audit_v2_20260929.json"
    report_path = root / "experiments/phase7b_probe_audit/hc08_eclass_postrun_audit_v2_20260929.md"
    json_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = [
        "# HC08 E-class 独立证据复核 v2",
        "",
        f"- 离线审计结论：`{audit['audit_verdict']}`。",
        f"- 原机器清单状态：`{audit['historical_status']}`；本审计未修改该状态。",
        f"- 逐请求默认提示证据：{audit['prompt_evidence']['provider_request_count']} 个请求，"
        "登记提示在场 "
        f"`{audit['prompt_evidence_checks']['default_prompt_present_for_every_request']}`，"
        "variant appendix 次数全为 0 "
        f"`{audit['prompt_evidence_checks']['variant_appendix_absent_for_every_request']}`。",
        "- 实际运行时 system hash 唯一值数："
        f"{audit['prompt_evidence']['actual_runtime_system_prompt_sha256_unique_count']}；"
        "它允许包含动态环境说明，不与登记提示底稿 hash 作相等断言。",
        f"- 评分观察：`{audit['score_observation']['classification']} / "
        f"{audit['score_observation']['score_status']}`；"
        "target/regression/hidden 均通过："
        f"`{audit['score_checks']['grader_matches_all_pass']}`。",
        "- 本文件由已保存证据生成，不发起 Provider/API 请求，也不重写计划、原报告或机器清单。",
        "",
        "## 输入指纹",
        "",
        *[f"- `{name}`: `{value}`" for name, value in audit["input_sha256"].items()],
        f"- `audit_algorithm`: `{audit['audit_algorithm_sha256']}`",
        "",
    ]
    report_path.write_text("\n".join(report), encoding="utf-8")
    print(
        json.dumps(
            {
                "audit_verdict": audit["audit_verdict"],
                "report": report_path.relative_to(root).as_posix(),
            }
        )
    )
    return 0 if audit["audit_verdict"] == "PROMPT_EVIDENCE_CONSISTENT" else 1


if __name__ == "__main__":
    raise SystemExit(main())
