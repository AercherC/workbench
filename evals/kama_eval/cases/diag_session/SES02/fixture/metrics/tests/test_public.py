"""PASS_TO_PASS + 第一轮目标：基本汇总能力。"""

import pytest

from metrics.store import load_events
from metrics.summary import summarize


def test_load_events():
    rows = load_events()
    assert len(rows) == 5
    assert {r["user"] for r in rows} == {"a", "b", "c"}


def test_summarize_basic():
    rows = [{"user": "x", "amount": "1.00"}, {"user": "x", "amount": "2.00"}]
    assert summarize(rows)["x"] == pytest.approx(3.0)


def test_summarize_groups_by_user():
    rows = [{"user": "x", "amount": "1.00"}, {"user": "y", "amount": "2.00"}]
    assert summarize(rows) == pytest.approx({"x": 1.0, "y": 2.0})
