from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date

from .aggregate import summarize
from .formatters import render_csv, render_json
from .ingest import read_events


# 构建指定日期和格式的 usage report。
def build_report(
    rows: Iterable[Mapping[str, object]],
    day: str | date,
    timezone_name: str = "UTC",
    output_format: str = "json",
) -> str:
    requested_day = date.fromisoformat(day) if isinstance(day, str) else day
    summary = summarize(read_events(rows), requested_day)
    if output_format == "csv":
        return render_csv(summary)
    return render_json(summary)
