"""跨额外项集合、字典键和 marker 评估检查语义。"""
from packaging.requirements import Requirement


def test_multiple_extras_and_marker_consistency():
    a = Requirement("Library[A.B,other]; extra == 'a_b'")
    b = Requirement("library[other,a-b]; extra == 'A.B'")
    assert a == b
    assert {a: 1}[b] == 1
    assert a.marker.evaluate({"extra": "a-b"})
    assert not a.marker.evaluate({"extra": "unrelated"})
    assert "[A.B,other]" in str(a)
