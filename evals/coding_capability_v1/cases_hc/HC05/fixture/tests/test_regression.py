"""確認不同 epoch 不會因 wildcard 歸一化而交叉匹配。"""
from packaging.specifiers import Specifier


def test_epoch_is_preserved_in_prefix_exclusion() -> None:
    assert not Specifier("==1.0.0.*", prereleases=True).contains("2!1.0")
    assert Specifier("==2!1.*", prereleases=True).contains("2!1.0.0")