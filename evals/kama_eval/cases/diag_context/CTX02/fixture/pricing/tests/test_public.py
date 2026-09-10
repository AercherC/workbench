"""PASS_TO_PASS：与分摊取整规则无关的稳定契约。"""

import pytest

from pricing.model import Bill, BillItem
from pricing.report import render, render_names
from pricing.audit import audit_line


def test_bill_total():
    bill = Bill([BillItem("a", 100), BillItem("b", 250)])
    assert bill.total_cents() == 350
    assert bill.names() == ["a", "b"]


def test_split_rejects_non_positive_people():
    from pricing.split import split_bill

    with pytest.raises(ValueError):
        split_bill(100, 0)


def test_split_even_case():
    from pricing.split import split_bill

    assert split_bill(100, 4) == [25, 25, 25, 25]


def test_report_renders_names():
    bill = Bill([BillItem("a", 100)])
    assert render_names(bill) == "a"
    assert "total=100" in render(bill, 2)


def test_audit_line():
    assert audit_line("u1", "pay", 1200) == "[u1] pay amount=1200"
