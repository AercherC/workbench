"""覆蓋未傳環境與多個缺省維度同時使用的情形。"""
from packaging.markers import Marker, default_environment


def test_default_and_partial_environments_are_supported() -> None:
    env = default_environment()
    marker = Marker(
        f'python_version == "3.10" and os_name == "{env["os_name"]}" '
        f'and sys_platform == "{env["sys_platform"]}"'
    )
    assert marker.evaluate({"python_version": "3.10"}) is True
    assert Marker('python_version == "3.13"').evaluate() == (env["python_version"] == "3.13")