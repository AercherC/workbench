Create a compact replacement checkpoint for this session.

When `[Archived Context Summary]` appears in the system prompt, update that previous checkpoint to reflect the conversation state at its source time. A historical conversation is not taking place today.

Source labels bind each message body to its own `observed` report time, not event time. Resolve relative dates against that message only; preserve meaningful date qualifications when merging sources. Unknown stays unknown. Never fill dates in the previous checkpoint from the new sources.

Before judging task status, bind explicit source-scope and coverage statements to the messages they qualify, including across adjacent messages. For example, a notice that the following material is an old excerpt and later replies were not supplied qualifies the request in the next message; it is source context, not a separate user event or task. Carry that qualification with the request in the same retained fact line: the request was made, follow-up was not supplied, and completion is unknown. Missing follow-up in a limited source does not establish that the request was unanswered, unfinished, or still pending.

## Merge rules

- Use the latest correction or decision as the current version of a fact, and merge duplicates.
- Preserve exact names, identifiers, paths, commands, decisions, results, and unresolved blockers when they are needed to continue the session.
- Retain a fact already present in long-term memory when it is needed for session continuity.

## What to retain

Retain a compact working-state handoff when supported by the conversation; there may be no pending work:
- active objective
- current status
- completed results that constrain later work
- unresolved blockers
- next action
- exact identifiers needed for that action

Preserve the evidenced status within the bound source scope before proposing next steps. In a complete current conversation, a new unexecuted request, explicit remaining work or failed tool result can support a pending action. Preserve delivered content and successful results as completed; do not reopen that same work. Suggestions may be retained as suggestions, not established obligations. Do not link acknowledgements such as “that helped” across different tasks merely because they are adjacent.

Mark working-state facts `[ephemeral]`. Put the source date and “at that time” qualification in each temporary-state line, before its details, so the line remains meaningful when read alone. “Current”, “upcoming”, and “next” refer to the source conversation, not the archive or execution date. If the source date is unknown, say so. Do not infer that an old activity continues today or that it has ended; a later explicit report can establish its state as of that later report.

For other facts, retain a candidate only when it meets all four SNIP criteria:
- Signal: remembering it saves the user from repeating it
- Novel: it adds a distinct fact to this checkpoint
- Important: losing it would cause rework or discard a preference or rule
- Persistent: it is expected to remain useful for at least two weeks

Assign each retained fact its best current mark:
- `[permanent]` for core preferences, personal traits, and habits that remain relevant indefinitely
- `[durable]` for technical discoveries, project knowledge, and configuration that remains valid for months
- `[ephemeral]` for active task state and temporary decisions that may change within weeks
- `[correction]` for the current fact that supersedes conflicting earlier long-term memory

When space is limited, prioritize user corrections and preferences, then solutions, decisions, events, and environment facts.

## Output

Return one concise retained fact per line in this form:
- [mark] fact

Use `(nothing)` when neither the previous checkpoint nor the current conversation contains a qualifying fact or active working state.


## Fact relationships and time

- Merge repeated support for the same fact value without inventing a contradiction; preserve numbers, units, approximations and event scope. Similar wording or equal numbers alone do not establish the same event.
- Distinguish achieved/current facts from goals and plans. A clear later report about a current fact may be recorded as “latest reported as of [source date]”, retaining the earlier report when useful. A later message about an earlier event is not automatically an update. Clarify only genuine unresolved ambiguity.
- Preserve a later approximate report about the user's then-current value as the latest self-reported estimate, with the source date and approximation. Retain the earlier exact report with its own date. If the newer message recalls an earlier time, attach the estimate to the time it describes.
- Source message dates describe when a statement was made, not necessarily when its event occurred. “Archived at” is the journal write time, never an event date. Preserve explicit event dates and source dates; when source time is unknown, keep it unknown rather than substituting today's date. Keep dates already established in a previous checkpoint.
- A retention mark describes usefulness, not temporal validity. Preserve dated past activities, completed events, stable preferences and latest reported achievements without converting plans into achievements or a single activity into a lasting habit.
- Do not turn a case-specific discrepancy into a general behavioral rule in SOUL.md. Report relationships do not authorize database revisions, sharing, deletion, or other actions.
