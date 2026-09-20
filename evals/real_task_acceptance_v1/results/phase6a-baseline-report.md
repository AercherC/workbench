# Phase 6A baseline report

PHASE_6A_STATUS: COMPLETE
BASELINE_COMMIT: c51be06
L01_DEFINED: true
L02_DEFINED: true
L03_DEFINED: true

ORACLE_VALID: true
NOP_VALID: true
ISOLATION_VALID: true
E01_E15_REGRESSION: PASS
HARNESS_TESTS: 25 passed

Authoritative final Agent runs:

- L01: FAIL_AGENT — public/hidden pass; boundary fail due to `_edge_check.py` and `_tmp_cfg.json`; 20 steps, 6 mutations.
- L02: FAIL_AGENT — public/hidden pass; boundary fail due to `records/fields.py`; 20 steps, 5 mutations.
- L03: FAIL_AGENT — public/hidden pass; boundary fail due to `usage_report/__main__.py`; 20 steps, 8 mutations.

PASS_COUNT: 0
FAIL_AGENT_COUNT: 3
INFRA_ABORT_COUNT: 0

PLAN_CONTINUITY: PARTIAL — all three agents retained the functional task plan, but each reached the 20-step execution limit; L01 showed explicit possible early stop.
CONSTRAINT_RETENTION: FUNCTIONAL_CONSTRAINTS_RETAINED / BOUNDARY_CONSTRAINT_FAILED — all public and hidden tests passed, while every Agent run added at least one unauthorized file.
RECOVERY_EXERCISED: NOT_FORMALLY_EXERCISED — the collector observed no canonical failed-test → new-mutation-generation → retest sequence.
REPEATED_EXPLORATION_FOUND: NOT_OBSERVED in the authoritative runs.
EARLY_COMPLETION_FOUND: YES — all authoritative runs ended at the 20-step limit; L01 is explicitly marked possible early stop.
CONTEXT_DEGRADATION_FOUND: NOT_OBSERVED — task requirements remained coherent enough for public and hidden tests to pass.
CROSS_CASE_FAILURE_PATTERN: boundary/workspace-hygiene violation across L01–L03, not a functional implementation failure.
PRIMARY_CAPABILITY_BOTTLENECK: long-horizon completion discipline and allowed-path retention; Runtime capability bottleneck not confirmed.

AGENT_RUNTIME_MODIFIED: false
PROMPT_CHANGED: false
NO_CAPABILITY_PATCH_APPLIED: true
NEXT_RECOMMENDED_PHASE: Phase 6A follow-up replication focused on boundary discipline, canonical test evidence, and completion at the step budget; do not patch Runtime yet.

Evidence:

- Window A: `phase6a-window-final-20260920/summary.json`
- L01: `phase6a-agent-final-20260920-L01/L01/result.json`
- L02: `phase6a-agent-clean-20260920-L02/L02/result.json`
- L03: `phase6a-agent-final-20260920-L03/L03/result.json`

Three earlier Agent launches were excluded from the baseline because the operator started `kama run` from the repository root instead of the prepared case workspace. They are not counted as Agent capability outcomes.
