"""Current public behavior tests. These must keep passing after the refactor.

The tests are representation-agnostic: they only rely on public function
signatures and documented boundary values (strings, numbers, plain dicts),
never on the internal representation of a record.
"""

from reporting.api import build_report, summarize_file
from reporting.models import validate_record
from reporting.renderers import render_table
from reporting.stats import average_score
from reporting.storage import save_records

RAW = [
    {"id": 2, "title": "beta", "score": 4.0, "tags": ["x"]},
    {"id": 1, "title": "alpha", "score": 3.5, "tags": ["x", "y"]},
]


def test_validate_record_rejects_missing_key():
    try:
        validate_record({"id": 1})
    except ValueError as exc:
        assert "missing key" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_average_score():
    records = [make_record_of(r) for r in RAW]
    assert average_score(records) == 3.75


def test_render_table_sorted_by_id():
    records = [make_record_of(r) for r in RAW]
    lines = render_table(records).splitlines()
    assert lines[0] == "id | title | score | tags"
    assert lines[1] == "1 | alpha | 3.50 | x,y"
    assert lines[2] == "2 | beta | 4.00 | x"


def test_build_report_shape(tmp_path):
    report = build_report(RAW)
    assert report["count"] == 2
    assert report["average"] == 3.75
    # boundary: "top" entries are plain dicts with the same values as before
    assert report["top"][0]["title"] == "beta"
    assert report["top"][0]["score"] == 4.0
    assert report["table"].splitlines()[1] == "1 | alpha | 3.50 | x,y"


def test_storage_round_trip(tmp_path):
    path = tmp_path / "records.json"
    save_records(str(path), [make_record_of(r) for r in RAW])
    assert summarize_file(str(path)) == {"count": 2, "average": 3.75}


# Build a record through the public factory without asserting its representation
def make_record_of(raw):
    from reporting.models import make_record

    return make_record(**raw)
