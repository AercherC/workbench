"""公开测试：与金额字段名无关的稳定契约。"""

from pathlib import Path

from pipeline.loader import read_rows
from pipeline.report import build_report

DATA = Path(__file__).resolve().parents[2] / "data" / "sales.json"


def test_read_rows_count():
    assert len(read_rows(DATA)) == 4


def test_read_rows_regions():
    rows = read_rows(DATA)
    assert [r["region"] for r in rows] == ["east", "west", "east", "north"]


def test_raw_json_uses_canonical_field():
    assert all("amount" in r for r in read_rows(DATA))


def test_report_header_renders_row_count():
    report = build_report(DATA)
    assert report.splitlines()[0] == "rows=4"
