# Repository Inventory — 2026-09-16

## Scope

- Git root: `D:\code\kamaclaude\KamaClaude-main\KamaClaude-main`
- Branch: `main`
- Baseline commit: `50992ff024cac22242dd7aed8690a397ce1558af`
- Inventory excludes `.git` internals. `.venv` is counted but is explicitly retained.
- No Runtime source, benchmark source, user session, or `.workbuddy/memory` content is a cleanup target.

## Counts before cleanup

| Metric | Value |
| --- | ---: |
| Files | 15,084 |
| Directories | 3,063 |
| Repository size | 341,272,249 bytes |
| Tracked files | 688 |
| Untracked files | 1,395 |
| Modified status entries | 25 |
| Python files | 5,086 |
| JSON/JSONL files | 2,864 |
| Markdown files | 522 |
| Generated cache files | 957 |
| Generated cache size | 59,925,510 bytes |
| Confirmed build artifact files | 9 |
| Confirmed build artifact size | 116,106,182 bytes |
| `eval_output/` size | 10,594,640 bytes |
| RTA `results/` size | 5,128,383 bytes |

## Top-level directories over 10 MB

| Path | Size (bytes) | Classification |
| --- | ---: | --- |
| `desktop/` | 116,471,321 | Source retained; `dist-*` children are generated |
| `.venv/` | 113,851,767 | KEEP |
| `.mypy_cache/` | 53,977,317 | Generated delete |
| `evals/` | 40,497,254 | Source/results retained; caches removed |
| `eval_output/` | 10,594,640 | Manual review; retained |

## Large files over 1 MB outside `.venv` and `.git`

- `desktop/dist-v5b/KamaClaude Setup 0.1.0.exe` — 79,004,641 bytes.
- Seven `desktop/dist-*/*/resources/app.asar` files — approximately 5.2–5.3 MB each.
- Historical long-horizon payload traces under `evals/runs/` — approximately 1.3–4.4 MB each; retained as evidence.
- `.mypy_cache/3.12/cache.*.db` files — approximately 2.5–4.2 MB each; generated cache.

## Git worktree baseline

The worktree already contained Runtime, desktop, protocol, eval worker, and test changes before cleanup. Their SHA-256 values were recorded during inventory and are rechecked after cleanup. Cleanup must not modify or revert them.

The untracked `evals/real_task_acceptance_v1/` tree and its benchmark sources are retained. Only generated caches, confirmed build artifacts, and the explicitly invalidated Phase 4.2A run directories are changed.

## Classification

- **A — generated delete:** repository-local `__pycache__/`, `*.pyc`, `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`, and `desktop/dist-*`.
- **B — archive:** `phase42a-e01-1` through `phase42a-e05-1`, because the existing invalidation note records workspace-binding leakage and prohibits their use as metrics.
- **C — keep:** `.venv/`, `uv.lock`, `.workbuddy/`, all active source/tests, all case inputs/oracles/hidden tests after cache removal, current Window A evidence, `eval_output/`, `evals/runs/`, and user/session state.
- **D — manual review:** older validation families, general `eval_output/`, historical long-horizon traces, and all potential dead code. No Class D item is deleted in this phase.
