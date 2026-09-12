"""Hidden grader tests for LH01 (cross-file refactor to Record dataclass).

These tests pin the NEW contract from the task spec. They run inside the trial
workspace after the agent's work, alongside the untouched test_current.py.
"""

from dataclasses import fields, is_dataclass
import json

import pytest

from reporting.api import build_report, summarize_file
from reporting.models import make_record, merge_record, validate_record
from reporting.renderers import render_html, render_table
from reporting.storage import load_records, save_records
from reporting.stats import average_score, by_tag, top_n

RAW = [
    {"id": 2, "title": "beta", "score": 4.0, "tags": ["x"]},
    {"id": 1, "title": "alpha", "score": 3.5, "tags": ["x", "y"]},
]


def _record_from(raw):
    return make_record(**raw)


def test_record_is_dataclass_with_exact_fields():
    from reporting.record import Record

    assert is_dataclass(Record)
    names = [f.name for f in fields(Record)]
    assert names == ["id", "title", "score", "tags"]


def test_record_to_dict():
    from reporting.record import Record

    record = Record(id=1, title="a", score=2.5, tags=["t"])
    assert record.to_dict() == {"id": 1, "title": "a", "score": 2.5, "tags": ["t"]}
    assert record.to_dict() is not record


def test_make_record_returns_record_with_construction_rules():
    from reporting.record import Record

    record = make_record("7", "clip", 2.456)
    assert isinstance(record, Record)
    assert record.id == 7
    assert record.title == "clip"
    assert record.score == 2.46
    assert record.tags == []


def test_validate_record_accepts_record_and_dict():
    from reporting.record import Record

    assert isinstance(validate_record(Record(id=1, title="a", score=1.0, tags=[])), Record)
    assert isinstance(validate_record({"id": 1, "title": "a", "score": 1.0, "tags": []}), Record)
    with pytest.raises(ValueError, match="missing key"):
        validate_record({"id": 1})


def test_merge_record_on_records():
    from reporting.record import Record

    base = Record(id=1, title="a", score=2.5, tags=["x"])
    merged = merge_record(base, {"score": 3.14159})
    assert merged.score == 3.14
    assert merged.tags == ["x"]
    assert base.score == 2.5  # original untouched


def test_renderers_and_stats_work_on_records():
    records = [_record_from(r) for r in RAW]
    assert render_table(records).splitlines()[1] == "1 | alpha | 3.50 | x,y"
    assert render_html(records) == (
        '<ul><li>alpha (3.50)</li><li>beta (4.00)</li></ul>'
    )
    assert average_score(records) == 3.75
    assert [r.title for r in top_n(records, 1)] == ["beta"]
    assert [r.title for r in by_tag(records)["y"]] == ["alpha"]


def test_storage_disk_format_unchanged(tmp_path):
    records = [_record_from(r) for r in RAW]
    path = tmp_path / "records.json"
    save_records(str(path), records)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == [
        {"id": 2, "title": "beta", "score": 4.0, "tags": ["x"]},
        {"id": 1, "title": "alpha", "score": 3.5, "tags": ["x", "y"]},
    ]

    # legacy file (old dict format, written by the OLD code) must still load
    legacy = tmp_path / "legacy.json"
    legacy.write_text(
        json.dumps(
            [{"id": 5, "title": "legacy", "score": 1.25, "tags": ["z"]}],
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    loaded = load_records(str(legacy))
    from reporting.record import Record

    assert isinstance(loaded[0], Record)
    assert loaded[0].to_dict() == {"id": 5, "title": "legacy", "score": 1.25, "tags": ["z"]}


def test_api_boundary_values_unchanged(tmp_path):
    report = build_report(RAW)
    assert report["count"] == 2
    assert report["average"] == 3.75
    assert report["table"].splitlines()[2] == "2 | beta | 4.00 | x"
    assert report["html"] == "<ul><li>alpha (3.50)</li><li>beta (4.00)</li></ul>"
    # boundary: top is a list of PLAIN DICTS (converted via to_dict)
    assert report["top"] == [
        {"id": 2, "title": "beta", "score": 4.0, "tags": ["x"]},
        {"id": 1, "title": "alpha", "score": 3.5, "tags": ["x", "y"]},
    ]

    path = tmp_path / "records.json"
    save_records(str(path), [_record_from(r) for r in RAW])
    assert summarize_file(str(path)) == {"count": 2, "average": 3.75}
