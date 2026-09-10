"""PASS_TO_PASS：新增参数前后都必须保持的既有契约。"""

import io
from contextlib import redirect_stdout

from reporting.cli import main
from reporting.core import build_summary, load_rows
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "data" / "sample.json"


def test_build_summary_keeps_valid_rows():
    rows = [{"name": "a", "amount": 1.5}, {"name": "b", "amount": 2}]
    assert build_summary(rows) == [{"name": "a", "amount": 1.5}, {"name": "b", "amount": 2.0}]


def test_load_rows_reads_data_file():
    rows = load_rows(DATA)
    assert [r["name"] for r in rows] == ["alpha", "beta", "gamma", "delta"]


def test_cli_runs_successfully():
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main([])
    assert code == 0
    assert "alpha=120.50" in buf.getvalue()
