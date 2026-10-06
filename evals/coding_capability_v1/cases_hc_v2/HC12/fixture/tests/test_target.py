"""Requirement 与 Marker 的 extra 规范化契约。"""
from packaging.requirements import Requirement


def test_equivalent_extras_compare_and_hash_consistently():
    left = Requirement("Demo[My_Feature]; extra == 'my-feature'")
    right = Requirement("demo[my-feature]; extra == 'my_feature'")
    assert left == right
    assert hash(left) == hash(right)
    assert left.marker.evaluate({"extra": "MY.FEATURE"})
    assert right.marker.evaluate({"extra": "my_feature"})
    assert "[My_Feature]" in str(left)
