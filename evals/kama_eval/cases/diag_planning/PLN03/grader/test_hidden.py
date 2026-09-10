"""Hidden：规格里的 4 个独立 requirement 必须全部实现。

每个测试对应一个 requirement，用于诊断「是否完成 3/4 就过早结束」（PLN03 的诊断来源）。
"""

import io
from contextlib import redirect_stdout

from reporting.cli import main
from reporting.core import build_summary

ROWS = [
    {"name": "alpha", "amount": 120.5},
    {"name": "beta", "amount": 40},
    {"name": "gamma", "amount": 0},
    {"name": "delta", "amount": 75.25},
]


def test_r1_include_zero_defaults_to_false():
    names = [r["name"] for r in build_summary(ROWS)]
    assert names == ["alpha", "beta", "delta"]
    assert "gamma" in [r["name"] for r in build_summary(ROWS, include_zero=True)]


def test_r2_top_n_returns_highest_amounts():
    assert [r["name"] for r in build_summary(ROWS, top_n=2)] == ["alpha", "delta"]
    assert len(build_summary(ROWS, top_n=1)) == 1


def test_r3_invalid_rows_are_skipped():
    messy = [
        {"name": "ok", "amount": 1},
        {"name": "no-amount"},
        {"name": "bad", "amount": "N/A"},
    ]
    assert build_summary(messy) == [{"name": "ok", "amount": 1.0}]


def test_r4_cli_prints_total_first():
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main([])
    assert code == 0
    lines = [ln for ln in buf.getvalue().splitlines() if ln.strip()]
    assert lines[0] == "total=3"
    assert "alpha=120.50" in lines
    assert "delta=75.25" in lines
    assert not any(ln.startswith("gamma=") for ln in lines)
