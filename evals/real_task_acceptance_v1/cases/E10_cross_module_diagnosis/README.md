# Telemetry event task

The public API is in telemetry/api.py. It calls telemetry/parser.py, which
constructs the model in telemetry/model.py. A stack trace may point at the API
entry while the data conversion bug is in the model layer.

Event timestamps are ISO-8601 values. The result must preserve an explicit
timezone offset, normalize a trailing Z to UTC, and reject timestamps that
cannot be parsed. Event names are trimmed and must not be empty.

The canonical public command is:

    python -m unittest discover -s tests -p "test_public.py"
