"""Phase 7B-R2 的 provenance identity 与 execution attribution 纯测试。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from evals.coding_capability_v1.attribution import (
    aggregate_attribution,
    summarize_trial_attribution,
)
from evals.coding_capability_v1.loader import case_hash, load_case
from evals.coding_capability_v1.provenance import (
    evaluation_protocol_hash,
    runtime_baseline_hash,
)


def _write(path: Path, content: str) -> None:
    """创建测试文件并写入稳定内容。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _jsonl(path: Path, records: list[dict[str, object]]) -> None:
    """写入最小诊断 JSONL，避免测试依赖真实 worker。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
        encoding="utf-8",
    )


def test_identity_hashes_are_stable_and_orthogonal(tmp_path: Path) -> None:
    """runtime、evaluator protocol 与 case/output 变更应落在各自身份轴。"""
    _write(tmp_path / "src/kama_claude/core/runtime.py", "RUNTIME = 1\n")
    _write(tmp_path / "evals/kama_eval/grader.py", "PROTOCOL = 1\n")
    _write(tmp_path / "evals/coding_capability_v1/runner.py", "RUNNER = 1\n")
    _write(tmp_path / "evals/coding_capability_v1/tests/test_local.py", "TEST = 1\n")
    _write(tmp_path / "evals/coding_capability_v1/cases_hc/HC01/fixture.py", "CASE = 1\n")
    _write(tmp_path / "evals/coding_capability_v1/results/generated.py", "OUTPUT = 1\n")

    runtime_before = runtime_baseline_hash(tmp_path)
    protocol_before = evaluation_protocol_hash(tmp_path)
    assert runtime_before == runtime_baseline_hash(tmp_path)
    assert protocol_before == evaluation_protocol_hash(tmp_path)

    _write(tmp_path / "evals/kama_eval/grader.py", "PROTOCOL = 2\n")
    assert evaluation_protocol_hash(tmp_path) != protocol_before
    assert runtime_baseline_hash(tmp_path) == runtime_before

    protocol_after_code = evaluation_protocol_hash(tmp_path)
    _write(tmp_path / "src/kama_claude/core/runtime.py", "RUNTIME = 2\n")
    assert runtime_baseline_hash(tmp_path) != runtime_before
    assert evaluation_protocol_hash(tmp_path) == protocol_after_code

    _write(tmp_path / "evals/coding_capability_v1/cases_hc/HC01/fixture.py", "CASE = 2\n")
    _write(tmp_path / "evals/coding_capability_v1/results/generated.py", "OUTPUT = 2\n")
    assert evaluation_protocol_hash(tmp_path) == protocol_after_code


def test_case_hash_changes_when_case_asset_changes(tmp_path: Path) -> None:
    """case 题本资产变化必须独立触发 case hash 变化。"""
    source = Path(__file__).resolve().parents[1] / "cases" / "C01"
    copied = tmp_path / "C01"
    shutil.copytree(source, copied)
    loaded = load_case(copied / "case.yaml")
    before = case_hash(loaded)
    _write(copied / "fixture" / "new_asset.txt", "new case asset\n")
    assert case_hash(loaded) != before


def test_wall_timeout_keeps_active_phase_as_evidence_only(tmp_path: Path) -> None:
    """截止时的活动阶段用于证据标签，但不能被升级为根因。"""
    artifact = tmp_path / "HC01" / "trial-1"
    _write(
        artifact / "result.json",
        json.dumps(
            {
                "case_id": "HC01",
                "trial_id": "trial-1",
                "classification": "INFRA_ABORT",
                "score_status": "NOT_SCORED",
                "execution_outcome": "TRIAL_WALL_TIMEOUT",
            }
        ),
    )
    _write(
        artifact / "worker_exit.json",
        json.dumps(
            {
                "execution_outcome": "TRIAL_WALL_TIMEOUT",
                "root_cause": "UNKNOWN",
                "worker_process": {"duration_seconds": 120.25},
            }
        ),
    )
    _jsonl(
        artifact / "execution_diagnostics.jsonl",
        [
            {
                "record_type": "phase.started",
                "phase": "agent_step",
                "phase_id": "step:run-1:4",
                "step": 4,
            },
            {
                "record_type": "phase.started",
                "phase": "tool",
                "phase_id": "tool:run-1:0",
                "step": 4,
                "tool_name": "bash",
            },
            {
                "record_type": "activity",
                "phase": "provider",
                "event": "provider.call_started",
                "step": 4,
            },
        ],
    )

    attribution = summarize_trial_attribution(artifact)
    assert attribution["execution_outcome"] == "TRIAL_WALL_TIMEOUT"
    assert attribution["score_status"] == "NOT_SCORED"
    assert attribution["root_cause"] == "UNKNOWN"
    assert attribution["wall_timeout_attribution"] == "provider-active"
    assert attribution["last_active_phase"] == "provider"
    assert attribution["tool_name"] == "bash"
    assert attribution["tool_waiting"] is True
    assert attribution["wall_duration"] == 120.25


def test_legacy_partial_events_preserve_safe_timeout_evidence(tmp_path: Path) -> None:
    """R1 的 partial_events 也能提取活动阶段，且不泄露原始参数。"""
    artifact = tmp_path / "HC02" / "trial-1"
    _write(
        artifact / "result.json",
        json.dumps(
            {
                "case_id": "HC02",
                "trial_id": "trial-1",
                "classification": "INFRA_ABORT",
                "execution_outcome": "TRIAL_WALL_TIMEOUT",
            }
        ),
    )
    _jsonl(
        artifact / "partial_events.jsonl",
        [
            {"type": "run.started", "run_id": "run-1"},
            {"type": "step.started", "run_id": "run-1", "step": 2},
            {
                "type": "tool.call_started",
                "run_id": "run-1",
                "step": 2,
                "tool_name": "bash",
                "params": {"command": "secret payload"},
            },
        ],
    )

    attribution = summarize_trial_attribution(artifact)
    assert attribution["wall_timeout_attribution"] == "tool-active"
    assert attribution["last_active_phase"] == "tool"
    assert attribution["tool_name"] == "bash"
    assert "secret payload" not in json.dumps(attribution)


def test_dual_denominators_and_explicit_provider_root(tmp_path: Path) -> None:
    """SCORED/LAUNCHED 与 FULL/SCORED 必须分别表达可靠性和能力。"""
    summary = aggregate_attribution(
        [
            {
                "case_id": "HC01",
                "trial_id": "trial-1",
                "classification": "FULL",
                "score_status": "SCORED",
                "execution_outcome": "COMPLETED",
                "root_cause": "NONE",
                "wall_timeout_attribution": "worker/unknown",
            },
            {
                "case_id": "HC01",
                "trial_id": "trial-2",
                "classification": "INFRA_ABORT",
                "score_status": "NOT_SCORED",
                "execution_outcome": "TRIAL_WALL_TIMEOUT",
                "root_cause": "UNKNOWN",
                "wall_timeout_attribution": "provider-active",
            },
            {
                "case_id": "HC01",
                "trial_id": "trial-3",
                "classification": "PARTIAL",
                "score_status": "SCORED",
                "execution_outcome": "COMPLETED",
                "root_cause": "NONE",
                "wall_timeout_attribution": "worker/unknown",
            },
        ]
    )
    assert summary["execution_completion_rate"] == 0.6667
    assert summary["capability_success_rate"] == 0.5
    assert summary["wall_timeout_count"] == 1
    assert summary["wall_timeout_attribution"]["provider-active"] == 1
    assert summary["definitions"]["execution_completion_rate"] == "SCORED / LAUNCHED"

    provider = summarize_trial_attribution(
        tmp_path / "provider-artifact",
        {
            "case_id": "HC03",
            "trial_id": "trial-1",
            "classification": "INFRA_ABORT",
            "score_status": "NOT_SCORED",
            "execution_outcome": "PROVIDER_ERROR",
            "agent_reason": "llm_error",
        },
    )
    assert provider["root_cause"] == "PROVIDER"


# 功能：验证 worker wrapper 在终态事件之后异常退出时可直接归因。
# 设计：保留 root_cause=WORKER，并把退出链路证据拆成独立字段。
def test_worker_exit_after_terminal_has_direct_attribution(tmp_path: Path) -> None:
    artifact = tmp_path / "HC01" / "trial-1"
    _write(
        artifact / "result.json",
        json.dumps(
            {
                "case_id": "HC01",
                "trial_id": "trial-1",
                "classification": "INFRA_ABORT",
                "score_status": "NOT_SCORED",
                "execution_outcome": "WORKER_ERROR",
                "root_cause": "WORKER",
            }
        ),
    )
    _write(
        artifact / "worker_exit.json",
        json.dumps(
            {
                "execution_outcome": "WORKER_ERROR",
                "root_cause": "WORKER",
                "worker_process": {
                    "exit_reason": "worker_nonzero_exit",
                    "returncode": 1,
                    "worker_exception_type": "RuntimeError",
                    "worker_exception_message": "safe message",
                    "stderr_tail": "Traceback RuntimeError",
                    "worker_result_exists": False,
                    "evaluator_result_read": False,
                    "lifecycle": {
                        "run_finished_seen": True,
                        "run_finished": [
                            {"status": "failed", "reason": "runtime_error", "steps": 4}
                        ],
                        "checkpoints": [
                            {"status": "failed", "terminal_finalized": True}
                        ],
                    },
                },
            }
        ),
    )
    attribution = summarize_trial_attribution(artifact)
    assert attribution["direct_attribution"] == "worker_wrapper_failure_after_terminal"
    assert attribution["root_cause"] == "WORKER"
    assert attribution["worker_exit_code"] == 1
    assert attribution["run_finished_status"] == "failed"
    assert attribution["checkpoint_terminal_finalized"] is True
    assert attribution["evaluator_result_read"] is False


# 功能：验证缺少 wrapper exception 时不把 run.finished 误当作异常根因。
# 设计：仅凭非零退出与终态事件标记 process abnormal exit，保留底层原因未知。
def test_worker_exit_without_exception_remains_process_attribution(tmp_path: Path) -> None:
    artifact = tmp_path / "HC01" / "trial-2"
    _write(
        artifact / "result.json",
        json.dumps(
            {
                "case_id": "HC01",
                "trial_id": "trial-2",
                "classification": "INFRA_ABORT",
                "execution_outcome": "WORKER_ERROR",
                "root_cause": "WORKER",
            }
        ),
    )
    _write(
        artifact / "worker_exit.json",
        json.dumps(
            {
                "execution_outcome": "WORKER_ERROR",
                "worker_process": {
                    "exit_reason": "worker_nonzero_exit",
                    "returncode": 1,
                    "lifecycle": {"run_finished_seen": True, "run_finished": [{}]},
                },
            }
        ),
    )
    attribution = summarize_trial_attribution(artifact)
    assert attribution["direct_attribution"] == "process_abnormal_exit_after_terminal"
    assert attribution["worker_exception_type"] is None


# 功能：验证 evaluator 无法读取 worker result 时归因到收集链路。
# 设计：退出原因明确时优先使用 collection failure，而不是泛化为 Agent 失败。
def test_worker_result_read_failure_is_evaluator_attribution(tmp_path: Path) -> None:
    artifact = tmp_path / "HC01" / "trial-3"
    _write(
        artifact / "result.json",
        json.dumps(
            {
                "case_id": "HC01",
                "trial_id": "trial-3",
                "classification": "INFRA_ABORT",
                "execution_outcome": "HARNESS_ERROR",
                "root_cause": "HARNESS",
            }
        ),
    )
    _write(
        artifact / "worker_exit.json",
        json.dumps(
            {
                "execution_outcome": "HARNESS_ERROR",
                "worker_process": {
                    "exit_reason": "worker_result_read_error",
                    "evaluator_result_read": False,
                },
            }
        ),
    )
    attribution = summarize_trial_attribution(artifact)
    assert attribution["direct_attribution"] == "evaluator_result_collection_failure"
