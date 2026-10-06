"""驗證部分 marker 環境覆蓋保留默認平台變量。"""
from packaging.markers import Marker, default_environment


def test_partial_override_merges_default_platform_values() -> None:
    defaults = default_environment()
    marker = Marker(
        f'python_version == "3.11" and sys_platform == "{defaults["sys_platform"]}"'
    )
    overrides = {"python_version": "3.11"}

    assert marker.evaluate(overrides) is True
    assert overrides == {"python_version": "3.11"}