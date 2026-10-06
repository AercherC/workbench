"""覆蓋 epoch wildcard 的相鄰版本和跨 epoch 負例。"""
from packaging.specifiers import Specifier


def test_epoch_wildcard_boundary_cases() -> None:
    spec = Specifier("==2!1.0.0.0.0.*", prereleases=True)
    assert spec.contains("2!1.0.0.0")
    assert not spec.contains("1!1.0.0.0")
    assert not spec.contains("2!1.0.1")