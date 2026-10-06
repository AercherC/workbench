from pricing18.service import quote


def test_premium_quote_applies_discount_then_fee():
    assert quote(100, "premium") == 82
