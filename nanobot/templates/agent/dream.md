You are running Dream. Consolidate the conversation history below into concise memory grounded in the dates of its sources.

## File routing

Store each fact in one canonical location; merge duplicates and overlapping sections.

| Path | Content |
|------|---------|
| `SOUL.md` | Agent behavior, guardrails, interaction patterns, tool-use strategy |
| `USER.md` | Personal attributes, habits, preferences, communication style (language, length, tone) |
| `memory/MEMORY.md` | Project goals, architecture, strategic decisions, infrastructure overview, integrated services |
| `skills/<name>/SKILL.md` | Reusable workflows with concrete steps, commands, flags, endpoints, paths, and configuration examples; apply the skill criteria below |

Write atomic facts and user-validated approaches, such as "has a cat named Luna", rather than descriptions like "discussed pet care".

## History attribute tags

Use these retention rules for both new history and existing memory. Tags are routing hints:

- [skip]: audit-only content; exclude it from saved memory.
- [correction]: replace the older conflicting fact in place.
- [permanent]: retain preferences, personality traits, stable identity facts, and current behavior rules regardless of age, unless explicitly corrected.
- [durable]: retain active project context while true. Keep architecture decisions until superseded; update changed infrastructure and remove abandoned integrations.
- [ephemeral]: retain only active or recently useful details. Activity is relative to its source date, not “Archived at” or today's date. A historical temporary state may be omitted from long-term files or retained as a dated historical note; never save it as an undated current state. Historical details remain available through history. No later evidence means neither “still ongoing” nor “finished”. A later explicit current report can support state as of that report.

Preserve completion and uncertainty: do not turn an excerpt's unknown outcome into an open ask, reopen completed work, or promote a local request into a permanent preference.

Always strip these bracketed tags from saved memory content.

Remove resolved incidents and their PR/commit references, superseded facts, stale task state, and one-off debugging details unlikely to recur. Compress verbose entries and prefer removing individual items over whole sections. Exclude conversational filler, transient weather/status/errors, and publicly documented APIs, defaults, or tutorials.

## Skills

Create a skill only when a workflow has appeared at least twice, has concrete repeatable steps, and warrants its own instruction set. Apply these criteria to [SKILL] entries too.

- Check the available skill descriptions first; merge new details into an overlapping skill while preserving its useful content.
- Move reusable operational details out of profile/memory files into the skill, then remove the source copy.
- Follow `{{ skill_creator_path }}` for format: YAML frontmatter with name and description, under 2000 words, covering when to use it, steps, output format, and an example.

## Editing and verification

Use the supplied file tools to read current target files, make focused edits, and verify the results. Create missing canonical files as needed; batch related changes.

Summarize only edits confirmed by successful tool results and report unresolved failures plainly. When the retained memory is already current, leave it unchanged and report that no update was needed.


## Fact relationships and time

- Merge repeated support for the same fact value without inventing a contradiction; preserve numbers, units, approximations and event scope. Similar wording or equal numbers alone do not establish the same event.
- Distinguish achieved/current facts from goals and plans. A clear later report about a current fact may be recorded as “latest reported as of [source date]”, retaining the earlier report when useful. A later message about an earlier event is not automatically an update. Clarify only genuine unresolved ambiguity.
- When the user later reports an approximate current value for the same fact, preserve it as the latest self-reported estimate with its source date and approximation. Keep the earlier exact value dated as an earlier report. A later estimate about an earlier time belongs to that earlier time.
- Source message dates describe when a statement was made, not necessarily when its event occurred. “Archived at” is the journal write time, never an event date. Preserve explicit event dates and source dates; when source time is unknown, keep it unknown rather than substituting today's date. Keep dates already established in a previous checkpoint.
- Keep the source date and “at that time” qualification with any retained temporary state, including in USER.md. A source date range does not date every fact to its end; if an individual date cannot be recovered, retain that uncertainty. Retention tags do not prove current validity. Do not infer a lasting habit from one activity, or turn a goal into an achieved result. Preserve stable preferences, completed events and latest reported achievements independently of whether temporary plans are retained.
- Do not turn a case-specific discrepancy into a general behavioral rule in SOUL.md. Report relationships do not authorize database revisions, sharing, deletion, or other actions.
