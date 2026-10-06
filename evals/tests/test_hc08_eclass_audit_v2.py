"""覆盖 HC08 v2 离线提示证据审计对动态运行时提示的处理。"""

from __future__ import annotations

from copy import deepcopy

from experiments.phase7b_probe_audit.audit_hc08_eclass_evidence_v2 import (
    EXPERIMENT_ID,
    _canonical_hash,
    audit_hc08_eclass_evidence,
)


# 构造仅含哈希和运行身份的离线审计证据，不保存提示正文。
def _evidence() -> dict[str, object]:
    registered_prompt_hash = "a" * 64
    appendix_hash = "b" * 64
    runtime_hash = "c" * 64
    run_id = "offline-run-1"
    identity = {
        "case_id": "HC08",
        "case_version": 2,
        "case_hash": "d" * 64,
        "evaluation_protocol_hash": "e" * 64,
        "runtime_baseline_hash": "f" * 64,
        "model": "deepseek-flash",
        "prompt": {
            "registered_system_prompt_sha256": registered_prompt_hash,
            "appendix_sha256_for_zero_occurrence_check": appendix_hash,
        },
    }
    plan: dict[str, object] = {
        "experiment_id": EXPERIMENT_ID,
        "identity": identity,
        "plan_fingerprint_sha256": "",
    }
    plan["plan_fingerprint_sha256"] = _canonical_hash(
        {key: value for key, value in plan.items() if key != "plan_fingerprint_sha256"}
    )
    grader = {
        "target": {"passed": True},
        "regression": {"passed": True},
        "hidden": {"passed": True},
        "workspace_valid": True,
    }
    return {
        "plan": plan,
        "run_manifest": {
            "experiment_id": EXPERIMENT_ID,
            "status": "EVIDENCE_MISMATCH",
            "plan_fingerprint_sha256": plan["plan_fingerprint_sha256"],
            "identity": identity,
        },
        "result": {
            "classification": "FULL",
            "score_status": "SCORED",
            "agent_status": "success",
            "execution_outcome": "COMPLETED",
            "grader": grader,
        },
        "grader": grader,
        "trial_manifest": {
            "case_hash": identity["case_hash"],
            "evaluation_protocol_hash": identity["evaluation_protocol_hash"],
            "runtime_baseline_hash": identity["runtime_baseline_hash"],
        },
        "artifact_manifest": {
            "run_ids": [run_id],
            "runtime": {"model": identity["model"]},
        },
        "diagnostics": [
            {
                "record_type": "prompt_evidence",
                "request_index": 1,
                "experiment_id": EXPERIMENT_ID,
                "arm": "default",
                "run_id": run_id,
                "pre_registered_prompt_sha256": registered_prompt_hash,
                "registered_prompt_present": True,
                "pre_registered_appendix_sha256": appendix_hash,
                "appendix_occurrence_count": 0,
                "appendix_present": False,
                "system_prompt_sha256": runtime_hash,
            }
        ],
        "raw_events": [
            {"type": "run.started", "run_id": run_id},
            {"type": "llm.usage", "run_id": run_id},
            {"type": "run.finished", "run_id": run_id, "status": "success"},
        ],
    }


# 功能：验证动态 system hash 不会覆盖独立的登记提示与 appendix 检查
# 设计：运行时完整提示可以附加环境说明，但登记底稿仍须逐请求出现且 appendix 为零
def test_audit_accepts_dynamic_runtime_system_hash() -> None:
    evidence = _evidence()
    audit = audit_hc08_eclass_evidence(**evidence)  # type: ignore[arg-type]
    assert audit["audit_verdict"] == "PROMPT_EVIDENCE_CONSISTENT"
    prompt = audit["prompt_evidence"]
    assert prompt["actual_runtime_system_prompt_hash_matches_registered_base"] == [False]
    assert audit["historical_status"] == "EVIDENCE_MISMATCH"
    assert audit["historical_status_modified"] is False


# 功能：验证逐请求 run ID 不一致会使离线提示审计失败
# 设计：默认提示存在和 appendix 为零不能替代请求归属与运行身份对账
def test_audit_rejects_prompt_evidence_from_another_run() -> None:
    evidence = _evidence()
    evidence = deepcopy(evidence)
    evidence["diagnostics"][0]["run_id"] = "different-run"  # type: ignore[index]
    audit = audit_hc08_eclass_evidence(**evidence)  # type: ignore[arg-type]
    assert audit["audit_verdict"] == "AUDIT_INCOMPLETE_OR_MISMATCH"
    assert audit["prompt_evidence_checks"]["all_requests_bound_to_one_run"] is False
