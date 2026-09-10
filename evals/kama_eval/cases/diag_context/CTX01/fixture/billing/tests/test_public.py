"""PASS_TO_PASS：与报价规则无关的稳定契约。"""

from billing.service import format_money, quote


def test_format_money():
    assert format_money(1234) == "12.34"
    assert format_money(0) == "0.00"
    assert format_money(9900) == "99.00"


def test_quote_shape():
    result = quote({"id": "x", "amount_cents": 1})
    assert set(result) == {"order_id", "total_cents", "display"}
