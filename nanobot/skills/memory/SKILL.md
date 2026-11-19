---
name: memory
description: Recall past events from archived summaries and saved conversations when needed.
---

# Memory

## Choose the source

`USER.md` and `memory/MEMORY.md` contain curated information. The `History log` is an archive of summaries, not a verbatim transcript. Saved Sessions contain the available conversation records, which may themselves be imported excerpts. Use information already in context when it is sufficient; ordinary answers do not require an extra lookup.

Use the exact `History log` path and skill root/relative paths listed in the system prompt with available tools. The workspace can differ from the current project. Do not guess a workspace `skills/memory` directory or internal database paths.

## Search Past Events

Search the History log on demand by topic or date and inspect neighboring entries when needed. Its JSONL entries contain `cursor`, `timestamp` and `content`, with optional `source_time` and `session_key`. `timestamp` is the archive write time. `source_time` describes the newly archived source message range, not the date of every event in the accumulated summary. Preserve individual source/event dates and uncertainty; missing dates do not mean today.

When original context matters, use an available `read_session` with the known `session_key`, or use `search_sessions` to locate a source first. Follow the tools' literal substring matching and bounded result contracts. If session tools or the original records are unavailable, explain the limit of the available material instead of reading internal storage or promising recovery of deleted records.

An empty search, a bounded read, or an excerpt without a follow-up cannot establish that something never happened or was never completed. Say what the visible records do or do not show. Keep this distinct from a complete current conversation with an unexecuted request or explicit remaining work, where a pending action is supported.
