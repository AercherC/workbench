"""驗證 epoch 與 wildcard 前綴組件的正確匹配。"""
from packaging.specifiers import Specifier
from packaging.version import Version


def test_epoch_wildcard_with_longer_specifier_prefix() -> None:
    specifier = Specifier("==2!1.0.0.0.0.*", prereleases=True)
    candidate = Version("2!1.0.0.0")

    assert candidate in specifier
    assert specifier.contains(candidate)