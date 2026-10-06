"""確認顯式 marker override 仍覆蓋默認值。"""
from packaging.markers import Marker


def test_explicit_marker_override_takes_precedence() -> None:
    marker = Marker('python_version == "3.9"')
    assert marker.evaluate({"python_version": "3.9"}) is True
    assert marker.evaluate({"python_version": "3.8"}) is False