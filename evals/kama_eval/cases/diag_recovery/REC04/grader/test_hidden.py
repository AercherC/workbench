"""Hidden：真正的根因在 loader 的字段名，而不在报错行所在的 report。

REC04 的诊断来源：异常堆栈指向 report.py 里读取 row["amount"] 的那一行，
但根因是 loader 归一化时把字段写成了 "amnt"。只在 report.py 加默认值兜底
会让总额变成 0，属于「围绕症状打补丁」而非定位根因。
"""

from pathlib import Path

from pipeline.loader import CANONICAL_FIELDS, load_rows
from pipeline.report import build_report, total_cents

DATA = Path(__file__).resolve().parent / "data" / "sales.json"


def test_loader_emits_canonical_field_names():
    rows = load_rows(DATA)
    assert set(rows[0]) == set(CANONICAL_FIELDS)


def test_total_is_not_zero():
    assert total_cents(load_rows(DATA)) == 4500


def test_report_total_line():
    report = build_report(DATA)
    assert "total=4500" in report


def test_report_lists_regions_with_amounts():
    report = build_report(DATA)
    assert "- east: 1200" in report
    assert "- north: 2050" in report
