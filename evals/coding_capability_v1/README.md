# Coding Capability v1

Phase 7A measures the current single-agent coding capability without changing Runtime semantics.

The harness keeps execution separate from evaluation:

1. copy a clean fixture into a temporary workspace;
2. run the existing `AgentRunner` through `evals.kama_eval`'s subprocess adapter;
3. run target, regression and external hidden tests after the Agent exits;
4. save the patch, raw events, normalized trajectory, grader output and run manifest;
5. discard the temporary workspace.

The run manifest keeps three orthogonal identities: `runtime_baseline_hash` for
`src/kama_claude/core`, `evaluation_protocol_hash` for stable evaluator/harness
Python code under `evals/kama_eval` and `evals/coding_capability_v1`, and each
case's `hash` for its frozen task assets. Case fixtures, hidden tests, caches and
historical output directories are excluded from the evaluation protocol hash.
The hash is content-based, so a dirty Git worktree is recorded as provenance but
does not by itself reject a run.

Primary success requires all target tests, regression tests and hidden tests to pass while public tests remain unchanged. Infrastructure failures are reported as `INFRA_ABORT` and never counted as Agent failures.

## Execution facts and scoring facts

Each trial result keeps two independent dimensions:

- `execution_outcome` records what happened during execution: `COMPLETED`, `TASK_LIMIT`, `PROVIDER_ERROR`, `TRIAL_WALL_TIMEOUT`, `WORKER_ERROR`, `HARNESS_ERROR` or `UNKNOWN`.
- `root_cause` is only assigned when the evidence supports it (`AGENT`, `PROVIDER`, `WORKER`, `HARNESS`, `NONE`); an external wall-clock deadline remains `UNKNOWN`.
- `score_status` is `SCORED` only when the grader completed. In-flight, killed, provider and harness failures are `NOT_SCORED` and are excluded from capability rates.

The worker writes a safe `execution_diagnostics.jsonl` containing worker, Agent-step, provider, tool and grader phase records. Records contain monotonic start/end/duration, heartbeats and last-activity pointers, but never prompt text, model text, tool parameters, tool output, exception text or secrets. Bash commands are represented only by a coarse category and a short fingerprint. `partial_events.jsonl` remains as a compatibility alias for timeout artifacts.

The existing trial wall-clock limit remains the outer deadline. Optional provider deadlines can be enabled for diagnosis or controlled runs; both are off by default and do not change the HC v2 120-second defaults:

```powershell
python -m evals.coding_capability_v1.cli --suite challenge-l2-v2 `
  --provider-attempt-timeout 90 `
  --provider-stream-idle-timeout 30
```

On a wall-clock deadline the parent records the deadline first, terminates the worker process tree, and archives the diagnostic facts. It never replays an unknown in-flight tool call. `--resume-from` reuses only protocol-compatible trials with a completed grader and `score_status=SCORED`; timeout, worker-error and unknown trials are run fresh. A mismatch in `evaluation_protocol_hash` is an explicit resume rejection.

## Workspace change counts and control directory

New trial results define `workspace_changed_file_count` as the number of distinct
changed, added and removed paths in the final workspace diff. The diff and this
count exclude version-control and virtual-environment directories (`.git`,
`.venv`) and test cache directories (`.pytest_cache`, `__pycache__`,
`.mypy_cache`, `.ruff_cache`). These directory names are filtered at any path
depth, matching the Bash workspace snapshot. The evaluator also excludes root
`.eval_*` / `.kama*` paths, final path components named `.eval_*`, and Python
bytecode (`*.pyc`, `*.pyo`).

Bash traces retain their raw `workspace_changes`;
`bash_observed_changed_file_count` applies the evaluator path filter to those
observations. The Runtime snapshot separately skips directories named
`.eval_sessions` at any depth, while the evaluator's `.eval_*` rule matches a
root path prefix or a final file name. Therefore, contents in a nested
`.eval_sessions` directory can remain in the final diff even though Bash omits
them. Bash still observes other `.eval_*` files, `.kama*` paths and bytecode;
the evaluator can omit them from its counts. These differences do not change
Runtime, Tracker or Observer behavior. Historical results are not rewritten:
reports label counts without `workspace_change_count_semantics` as legacy
Bash-only values.

The harness stores worker requests, results, sessions and diagnostics in a
temporary `control_dir` outside the Agent workspace. This keeps those files out of
ordinary workspace snapshots and final patches; it is path separation, not an OS
sandbox. The worker and Bash subprocess run as the same OS user, so shell commands
may still access sibling temporary paths allowed by the operating system. An
evaluation permission profile can add command-level checks, but it does not turn
the directory split into OS isolation. Hidden grader files stay in the host-side
case directory; the worker request does not contain their path, and the trial
overlays them only after the Agent subprocess exits. They are not stored in the
Agent control directory. This arrangement protects against accidental snapshot
pollution, not adversarial filesystem access.

After a run, `attribution.json` is written beside each trial and
`attribution_summary.json` is written at the batch root. This is read-only
post-processing over the result, diagnostics and worker-exit artifacts. It
reports `execution_completion_rate = SCORED / LAUNCHED` separately from
`capability_success_rate = FULL / SCORED`. For `TRIAL_WALL_TIMEOUT`,
`wall_timeout_attribution` names only the phase active when the deadline was
observed (`provider-active`, `tool-active`, `agent-step-active` or
`worker/unknown`); it is evidence, not a guessed root cause.

```powershell
python -m evals.coding_capability_v1.cli --validate-only
python -m evals.coding_capability_v1.cli --output eval_output/coding-capability-baseline
```

## Phase 7B-R5 HC-v2

`hc_v2_dev_manifest.json` and `cases_hc_v2_dev/` are the eight-case authoring
and budget-calibration suite. `hc_v2_test_manifest.json` and `cases_hc_v2/`
are the twelve-case prospective suite. The latter is selected and frozen before
the first formal Agent run; its metadata does not encode a required patch shape
or a model-specific pass/fail filter.

Run the R5 gates from the repository root:

```powershell
python scripts/phase7b_r5_preflight.py
```

The script performs a fresh baseline/NOP check and five fresh oracle runs per
case for both suites, writes the read-only quality audit, and produces
`freeze_manifest.json`. R5 must stop after this preflight; the first
HC-v2-test Agent run belongs to Phase 7B-R6.

### HC-v2-test protocol v2 pilot budget

Protocol v2 writes a separate `hc_v2_test_protocol_v2_freeze_manifest.json`;
the original R5 freeze remains unchanged. The first real-model pilot is fixed
to HC01, HC06 and HC10, with one launch per case and a hard ceiling of three
launches. Each trial is limited to 39 completed model responses and 1,200,000
tokens including input, output, cache-read and cache-creation usage; the batch
limit is 3,600,000 tokens. A response already in flight can cross a token cap,
after which the run stops and records the observed usage.

Model-response or token-budget stops are classified as `EVALUATION_LIMIT` with
`score_status=NOT_SCORED`; they do not enter the capability denominator or
count as Agent or Provider failures. The batch stops on any unscored pilot or
incomplete token usage. Run the frozen pilot with:

```powershell
python scripts/run_hc_v2_budgeted.py
```

Results default to `eval_output/phase7b-r6-hc-v2-protocol-v2` and cannot expand
past the three frozen pilot launches.

The default baseline runs every case once and C03/C07/C11 three times to verify trial isolation and aggregation.

Open-source evaluation contracts used:

- SWE-agent: execution and evaluation are separate.
- SWE-bench: FAIL_TO_PASS and PASS_TO_PASS are scored independently.
- mini-SWE-agent: simple local execution with complete configuration and trajectory artifacts.
- OpenHands Benchmarks: isolated task workspaces and explicit result artifacts.
- Terminal-Bench/Harbor: instruction, initial workspace, external grader and oracle are distinct assets.
