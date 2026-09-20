# Usage report

The package ingests event mappings and exposes `build_report` for JSON or CSV output.
The older `summarize(events, day)` API is used by existing callers and treats the day as UTC.
The command-line adapter reads JSON rows from stdin.
