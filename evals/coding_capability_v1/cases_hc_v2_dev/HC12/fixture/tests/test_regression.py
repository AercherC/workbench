"""无关 requirement 和已有 marker 行为保持不变。"""
from packaging.requirements import Requirement


def test_distinct_extras_and_plain_names():
    assert Requirement("demo[a]") != Requirement("demo[b]")
    assert Requirement("other[a]") != Requirement("demo[a]")
    assert Requirement("demo[a]; python_version >= '3'").marker.evaluate({"python_version":"3.12"})
