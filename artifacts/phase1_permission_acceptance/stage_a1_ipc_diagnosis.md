# Stage A.1 IPC event delivery diagnosis

## KNOWN

- Phase 1 Permission contract remains unchanged.
- The first clean trial stopped at a CLI presentation exception, not at Permission or Core event production.
- The CLI waited only on `finished`; the background `SocketClient.run_event_loop()` task could terminate without waking it.
- Windows default `sys.stdout.encoding` in the trial was `gbk`.

## FIRST_DIVERGENCE

`StdoutPrinter.handle()` in `src/kama_claude/cli/commands/run.py`, on the first
`tool.call_finished` event, formatted the Unicode `✓` marker. The write raised
`UnicodeEncodeError: 'gbk' codec can't encode character '\u2713'`.

The event had already reached the CLI-side presentation handler, so this was
after Core EventBus, broadcaster, socket write, client `readline`, JSON decode,
and `_dispatch`.

## ROOT_CAUSE

CONFIRMED: the presentation handler failed on a Windows-incompatible output
character. The failure was amplified into a hang because the reader task had no
termination contract and CLI did not observe that task.

## CODE_LOCATION

- Root cause: `src/kama_claude/cli/commands/run.py:57-65`, `StdoutPrinter.handle`.
- Failure amplifier: `src/kama_claude/core/transport/socket_client.py:127-161`,
  `SocketClient.run_event_loop`.
- Lifecycle wait: `src/kama_claude/cli/commands/run.py:168-211`, `_run_async`.

## OLD_CODE_TO_DELETE_OR_SIMPLIFY

- Silent `ConnectionResetError`/`OSError` break in `SocketClient.run_event_loop`.
- Silent JSON decode discard in `SocketClient._dispatch`.
- CLI's unbounded `await finished.wait()` without observing the reader task.
- Unicode status markers that are not encodable by the supported Windows CLI
  output path.

## MINIMAL_CHANGE

- Record reader termination reason, event count, last event type/run id, and
  exception details.
- Make EOF, read, JSON decode, and dispatch failure explicit to the CLI.
- Race `finished.wait()` against the reader task and return `INFRA_ABORT`-style
  nonzero failure when the reader ends first.
- Replace the two status markers with ASCII `OK`/`ERROR`.
- Add deterministic tests for EOF, read failure, invalid NDJSON, handler
  failure, ASCII rendering, and CLI early termination.

## REAL_E02_ACCEPTANCE

Run: `E02-local-clean-trial-phase1-acceptance-20260919-02`

- `permission_requested_count = 0`
- `pending_permissions = 0`
- `run.finished = success` in Core events
- CLI received and printed `[run] success`
- CLI process exit code `0`
- target Bash and canonical public test command executed
- public tests: PASS
- hidden tests: PASS
- verifier `final_outcome = PASS`

## DO_NOT_TOUCH

- Permission implementation and Phase 1 contract
- Planning, Recovery, Completion, max_steps, Workspace Binding, Provider,
  SubAgent, and tool behavior
- Phase 2 tool event lifecycle semantics
- reconnect, replay, durable cursor, ack, retry queue, heartbeat, or other
  transport hardening
