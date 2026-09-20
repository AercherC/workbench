# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Install / sync dependencies
uv sync

# Lint
uv run ruff check src tests scripts
uv run mypy src

# Tests
uv run pytest tests/unit -v           # unit only (fast, no daemon)
uv run pytest tests/integration -v    # needs no running daemon; fixture spawns one
uv run pytest tests/ -v               # all

# Single test
uv run pytest tests/unit/test_envelope.py::test_request_roundtrip -v

# Regenerate WIRE_PROTOCOL.md after changing bus models
uv run python scripts/gen_protocol_doc.py

# Verify WIRE_PROTOCOL.md is in sync (used in CI equivalent)
uv run python scripts/gen_protocol_doc.py --check

# Run daemon manually
uv run kama-core                        # foreground; Ctrl+C to stop
KAMA_PORT=8000 uv run kama-core        # override port

# Send a ping
uv run kama ping
uv run kama --version
```

## Architecture

This is a **dual-process** local AI agent system. `kama-core` is a persistent daemon; `kama` and `kama-tui` are clients that connect to it over a Unix domain socket.

```
kama-core (daemon)
  └─ listens on 127.0.0.1:7437 (TCP)
       ↑ JSON-RPC 2.0 NDJSON
kama (CLI)   kama-tui (TUI, S2+)
```

**`kama-tui` is the primary frontend.** All user-facing work on task management, observability, and interaction should be designed for and validated in the TUI first. The `kama` CLI exists only for quick scripted testing and debugging — it is not a product surface. When implementing features that touch the user interface, invest in the TUI layout, event rendering, and keyboard interactions. Do not shortcut TUI work by pointing to the CLI as an alternative.

### Protocol layer (`src/kama_claude/core/bus/`)

All IPC messages are typed pydantic v2 models with a **discriminated union on the `type` field**. This is the contract boundary — adding a new command or event means adding a new model class to `commands.py` or `events.py` and extending the `Command`/`Event` union.

- `envelope.py` — `JsonRpcRequest`, `JsonRpcSuccess`, `JsonRpcError`, error code constants, `make_error()`
- `commands.py` — `Command` union（ping / agent.run / event.subscribe / session.* / permission.respond / config.get 及对应 Result）
- `events.py` — `Event` union（core / run / step / tool / llm / log / session / permission / subagent / skill 各族）

`WIRE_PROTOCOL.md` is **generated** from these models by `scripts/gen_protocol_doc.py`. Always regenerate and commit it after changing bus models.

### Transport layer (`src/kama_claude/core/transport/`)

- `socket_server.py` — TCP server (`asyncio.start_server`); reads NDJSON lines, dispatches to registered `CommandHandler`s, handles JSON-RPC error cases. On `start()`, probes `host:port` first — errors if another daemon is already listening. Handlers registered via `server.register("method.name", handler_fn)`.

### Config (`src/kama_claude/core/config.py` + `src/kama_claude/core/config_loader.py`)

Four-tier priority: **built-in defaults → `~/.kama/config.toml` → `.env` → env vars**.

The `.env` source is resolved by `config_loader.py`, **not** by cwd. Runtime dotenv precedence (first
match wins, and the file never overrides a real process environment variable):

1. existing process environment (always wins)
2. explicit `KAMA_ENV_FILE` (absolute, or relative to cwd since the user named it explicitly)
3. `~/.kama/.env` (long-term recommended location)
4. development-only legacy fallback: the application source root's `.env` (located from the package's
   own path via `pyproject.toml` + `src/kama_claude`, never from `Path.cwd()`)

**Security boundary:** a workspace is data/code input, never a trusted credential source. A `.env`
inside the current working directory (e.g. a downloaded repo) is **never** loaded, so a project
cannot silently change provider endpoint/credentials. `load_runtime_environment()` runs once at
daemon startup, before `KamaConfig` instantiation and provider construction.

**Single credential entry point:** `core/config_loader.py` is the *only* module allowed to call
`load_dotenv`. Every other caller — including the KamaEval worker, which used to do its own
`load_dotenv(_PROJECT_ROOT / ".env")` because its subprocess cwd is an isolated workspace — must go
through `load_runtime_environment()`. A guard test
(`test_dotenv_loading_is_centralised_in_config_loader`) fails the suite if a second dotenv source
reappears anywhere under `src/` or `evals/`.

S0 keys: `host` (default `127.0.0.1`), `port` (default `7437`), `log_level`, `log_file`. Config file is silently skipped if absent; unknown keys cause a hard exit.

Relevant env vars: `KAMA_CONFIG`, `KAMA_HOST`, `KAMA_PORT`, `KAMA_LOG_LEVEL`, `KAMA_LOG_FILE`, `KAMA_LOG_FORMAT`.

### Daemon entry (`src/kama_claude/core/app.py`)

`CoreApp.run()` is the single async entry point: loads config → sets up logging → creates `SocketServer` → registers handlers → waits for `SIGINT`/`SIGTERM` → calls `server.stop()`. Adding new handlers: instantiate a handler method on `CoreApp` and call `server.register()`.

### CLI daemon lifecycle (`src/kama_claude/cli/commands/core.py`)

`kama core start` spawns a detached background daemon; on Windows it needs `CREATE_NO_WINDOW |
DETACHED_PROCESS`, or the daemon dies with the parent's console and `status` reports "not running"
right after "started".

The spawned `Popen` is **fire-and-forget** and must be disowned via `_disown()` (sets
`returncode = 0`) right after creation, before any `return` / `sys.exit()`. Otherwise `Popen.__del__`
polls the child process handle during interpreter shutdown, and Windows prints a bogus
`Exception ignored ... OSError: [WinError 6] 句柄无效` traceback — harmless but reads like a failed
start. Pinning test: `test_cli_core_lifecycle.py`.

### Bash tool shell & encoding (`src/kama_claude/core/tools/builtin/bash.py`)

The tool is named `bash`, so models send POSIX syntax (`tail`, heredocs, `$(( ))`, `/d/` paths).
On Windows `create_subprocess_shell` would run **cmd.exe**, which fails on all of those —
so the tool resolves a real bash first (`_resolve_bash`: PATH → derived from `git.exe` → Program
Files; Windows system shell aliases are explicitly excluded) and runs `bash -c <command>` via
`create_subprocess_exec`. When no bash exists it falls back to the old `create_subprocess_shell`
behavior. Output decoding follows the chosen shell (`_decode_output(prefer_local=...)`): cmd.exe
always emits the local ANSI code page (`mbcs`, never trust
`locale.getpreferredencoding` — a process with `PYTHONUTF8=1` reports utf-8), while Git Bash
emits UTF-8 (children get `PYTHONUTF8=1` so piped python also emits UTF-8). Never decode
"UTF-8 first" for cmd output: some GBK strings happen to be valid UTF-8 and silently turn into
Greek gibberish. Pinning tests: `test_bash_shell.py`.

### AgentLoop act/verify closed loop (`src/kama_claude/core/loop.py`)

The act phase executes a step's tool calls in **maximal consecutive runs**: pure-read calls (semantic profile `READ` + `WorkspaceEffect.NONE`) run concurrently via `asyncio.gather`; bash (black-box `POSSIBLE`), structured writes, plan and unknown tools stay sequential. Reads are never reordered ahead of a preceding write — parallelism only exists *inside* a run of consecutive reads. The parallel-safety decision derives from `profile_action`; do not introduce a second classification table.

Verification reminder: when a step contains a successful structured write and no successful verification afterwards (bash `VERIFICATION_HINTS` match), one `<system-reminder>` text block is appended to the tail of that step's tool_result user message — once per offending step, never re-injected by later read-only steps. The reminder is a plain text block mixed into a tool_result message: legal for both provider paths (Anthropic passes content through; `_messages_to_openai` splits tool_result blocks into `role:"tool"` messages and the text into a trailing user message), and budget truncation/compaction handle blocks per-type. Switches: `[agent] parallel_reads` / `verify_reminder` (env `KAMA_PARALLEL_READS` / `KAMA_VERIFY_REMINDER`), both default true; subagent loops inherit the defaults. Pinning tests: `test_loop_act_verify.py`.

### Edit toolchain & file-state tracking (`src/kama_claude/core/tools/`)

File tools form a read-state-checked chain: runner/subagent build one `FileStateRegistry` per run (path → mtime+size fingerprint at last read/write) and inject it into `read_file` / `write_file` / `edit`. Overwriting an existing file without a prior fresh read is refused ("File has not been read yet…"), and editing after an external modification is refused too — **except** for the CC v2.1.208 compromise in `edit`: if `old_string` still matches the current disk content (uniquely, or via the CRLF-aligned exact fallback), the edit proceeds with an explicit note instead of refusing; write has no such disambiguation space and stays strict.

`write_file` writes with `newline=""` so disk bytes match the model's content exactly — without it, Windows text-mode `\n → \r\n` translation silently breaks edit's exact matching on the next turn. Do not add fuzzy-matching levels to `edit`（拍板：只做精确匹配 + 唯一性守卫；模糊级联是在猜模型意图，见 docs/next_phase_gap_analysis.md）. `glob` / `grep` are pure reads (semantics READ+NONE → parallel-safe, permission ALLOW) and must stay listed in both semantics `_READ_TOOLS` and `DEFAULT_POLICIES` — an unlisted tool falls back to ASK and prompts on every call. bash and MCP side effects deliberately do NOT update the registry: any out-of-band change makes the run's fingerprint stale and forces a re-read. Pinning tests: `test_edit_tools.py`.

`read_file` returns **cat -n style numbered pages** (T4, CC-aligned): up to `limit` lines (default/max 2000) from 1-based `offset`, long lines truncated at 2000 chars with a marker, and a `[showing lines X-Y of N; continue with offset=…]` tail when more remain. The old 256KB reject is raised to 10MB since output is now bounded per page. `glob` / `grep` respect **.gitignore** via `core/tools/gitignore.py` (a conservative gitignore subset: `!` negation, dir-only trailing `/`, anchored patterns, `**` in the three canonical positions, last-match-wins) plus an always-skip list (`.git`, `node_modules`, `__pycache__`, `.venv`, caches, IDE dirs) — a missing/unknown gitignore form errs toward *not* ignoring, never toward hiding source files. The gitignore scope root is the bound workspace (daemon cwd when unbound), loading root + one-level-deep `.gitignore` files. Pinning tests: `test_gitignore.py`, `test_edit_tools.py`.

### Background subagent completion push (`src/kama_claude/core/subagent/registry.py`)

Background subagents (`spawn_agent` with `run_in_background=true`) are never polled: AgentLoop calls `BackgroundTaskRegistry.drain_completed()` before each LLM call and injects finished tasks as a `<task-notification>` block inside a `<system-reminder>` appended to the trailing user message (CC v2.1.234 semantics; OpenCode injects a `synthetic` part from an external fiber — same contract, single-writer loop). Drain is consume-once, so a task can never be announced twice; `agent_result` queries are independent of the consumed marker. `end_turn` with unconsumed tasks does NOT block termination (P1 boundary — transactional completeness belongs to Recovery). The injection merges into a trailing user message of any shape (the goal string is upgraded to content blocks) to keep roles alternating — Anthropic rejects consecutive user messages. Switch: `[agent] subagent_notify` (env `KAMA_SUBAGENT_NOTIFY`), default true; runner passes the registry to AgentLoop only when enabled. Pinning tests: `test_subagent_notify.py`.

### Pre-end-turn verification reminder / A2 (`src/kama_claude/core/loop.py`)

The act/verify loop's run-level backstop: when the model calls `end_turn` while
`semantics_tracker.mutated_without_verify()` is still true (structured writes happened,
never verified in this run), AgentLoop injects one `<system-reminder>` ("unverified
changes; run tests/lint or re-read before finishing — not a new requirement") via
`append_step_note` and continues one more step instead of terminating. Anti-death-loop
is the core design point, enforced by three bounds: the reminder fires **at most once per
run** (instance flag — the second `end_turn` passes through even when still dirty;
unverified facts are left to the tracker snapshot and eval reconciliation, never blocked),
it is inert without a tracker (subagent child loops), and it requires **≥2 remaining
steps** (one to verify + one to finish) so a would-be success is never mechanically
pushed into `exceeded_max_steps`. P3 data (REC01-04 vs smoke E01) showed the model
verifies only under explicit instruction — this is the runtime fallback. Switch:
`[agent] verify_before_end` (env `KAMA_VERIFY_BEFORE_END`), default true. Pinning
tests: `test_loop_act_verify.py` (A2 section).

### RepetitionGuard / doom-loop L1 (`src/kama_claude/core/loop_guard.py`)

Generic repetition detector (OpenCode's `doom_loop` permission key is the closest
reference; here it is a reminder, not an ASK): the key is `(tool_name, normalized
params)` — bash uses `command.strip()`, everything else `json.dumps(params,
sort_keys=True)`; `tool_use_id` never participates. **Strictly consecutive** calls with
the same key fire at ≥3 (`REPEAT_THRESHOLD` module constant, deliberately not a config
key); any different key resets the streak; **success and failure both count** (repeated
successful reads of the same file are just as doomed — the tracker's failure chains stay
orthogonal, the guard never writes tracker state). Per-key throttle: at most one
reminder per key per run — the reminder itself must not become the new loop. The
observation point is submission time in `_execute_tool_calls` (before any execution,
order = model's given order), which is exactly `_run_call`'s submission order since
`_run_call` is only called from there; the note is injected after all tool results are
appended, sharing `append_step_note` with the other reminders. Escalation (L2 ASK /
L3 termination) is deliberately left for batch data. Switch:
`[agent] doom_loop_reminder` (env `KAMA_DOOM_LOOP_REMINDER`), default true; `None`
guard = zero diff. Pinning tests: `test_loop_guard.py`.

### Subagent dispatch cap (P2 minimal cut)

`SpawnAgentTool` allows **one dispatch per run**: the tool instance is created per registry (per run), so an instance-level flag is naturally a run-level quota. The check sits *after* pydantic validation and profile loading — a malformed call does not burn the quota. A rejected second call returns an actionable error (continue directly / use agent_result). Together with the existing nesting cap (depth < 1, i.e. max two levels) this bounds the subagent tree: one run → one child → no grandchildren. The tool description states the cap — behavior guidance for the model is part of the mechanism. Pinning tests: `test_spawn_limit.py`.

### Testing

Integration tests in `tests/conftest.py` spawn a real daemon subprocess using a random free port (via `free_port` fixture). The fixture finds a free port, releases it, passes it to the daemon via `KAMA_PORT`, then polls `asyncio.open_connection` until the daemon is ready.

### Code style

All functions must have a **single-line Chinese comment** immediately above the `def` line explaining what the function does. Example:

```python
# 发送 JSON-RPC 响应并刷新写缓冲区
async def _send(self, writer: asyncio.StreamWriter, msg: BaseModel) -> None:
    ...
```

Do not write multi-line docstrings; one concise Chinese line is enough.

**Test functions** require **two Chinese comment lines** immediately above the `def` line:

```python
# 功能：验证 publish 后订阅者能收到事件对象
# 设计：用内联 handler 收集事件引用，断言 is 而非 ==，排除序列化中间步骤的干扰
async def test_publish_reaches_subscriber() -> None:
    ...
```

- `# 功能：` — 该测试验证的具体行为或不变式，一句话说清楚"测什么"
- `# 设计：` — 为什么选择这种测试方式：覆盖了什么边界条件、为什么用这个 stub/fixture、这种断言方式相比其他方式的优势

两行注释缺一不可。功能行让读者 5 秒内判断测试意图；设计行让读者理解测试背后的决策，而非只看到操作步骤。

### Design docs (outside the repo)

The planning documents live in `../docs/` (sibling of this repo, not committed here):
- `agent_development_plan.md` — staged development roadmap S0–S8
- `s0_implementation_plan.md` — detailed S0 decisions and rationale
- `agent_functional_outline.md` — full feature catalogue

