"""Public API composing models/renderers/storage/stats/exporters."""

from reporting.exporters import export_csv
from reporting.models import make_record, validate_record
from reporting.renderers import render_html, render_table
from reporting.storage import load_records, save_records
from reporting.stats import average_score, by_tag, top_n


# Build the standard report payload for a list of raw field dicts
def build_report(raw_records):
    records = [validate_record(make_record(**raw)) for raw in raw_records]
    return {
        "count": len(records),
        "average": average_score(records),
        "table": render_table(records),
        "html": render_html(records),
        "top": top_n(records, 2),
    }


# Summarize records from a saved file
def summarize_file(path):
    records = load_records(path)
    return {"count": len(records), "average": average_score(records)}


__all__ = ["build_report", "summarize_file", "export_csv", "by_tag", "render_table"]
