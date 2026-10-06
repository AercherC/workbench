"""Phase 7B 行为比较必须与 outcome reward 解耦。"""

from evals.coding_capability_v1.analysis import summarize_behavior
from evals.coding_capability_v1.schema import CapabilityTrialResult


def _trial(classification: str, steps: int, verified: bool) -> CapabilityTrialResult:
    return CapabilityTrialResult(
        case_id="H01",
        trial_id="trial-1",
        classification=classification,
        agent_status="success",
        metrics={
            "steps": steps,
            "tool_calls": steps + 1,
            "verified_after_mutation": verified,
        },
        artifact_dir="artifact",
    )


def test_behavior_summary_groups_outcomes_without_reclassification() -> None:
    """诊断聚合只观察既有 classification，不得改写 outcome。"""
    trials = [_trial("FULL", 4, True), _trial("PARTIAL", 8, False)]
    summary = summarize_behavior(trials)
    assert summary["FULL"]["median_steps"] == 4
    assert summary["PARTIAL/FAIL"]["median_steps"] == 8
    assert summary["FULL"]["verified_after_mutation_rate"] == 1.0
    assert [trial.classification for trial in trials] == ["FULL", "PARTIAL"]
