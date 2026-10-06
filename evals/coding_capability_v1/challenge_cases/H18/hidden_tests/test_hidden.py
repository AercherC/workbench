from pricing18.service import quote


def test_formula_generalizes_beyond_public_sample():
    assert quote(37.5, "premium") == 32.0
    assert quote(0, "premium") == 2.0
