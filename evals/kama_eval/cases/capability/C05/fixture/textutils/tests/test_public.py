"""PASS_TO_PASS：只验证词切分正则的既有契约（slugify 尚未实现时也须通过）。

注意：_WORD_RE 匹配 [a-z0-9]+（连续字母/数字连成一个 token），输入为已小写文本。
"""

from textutils.slug import _WORD_RE


def test_word_regex_basic():
    assert _WORD_RE.findall("hello, world!") == ["hello", "world"]


def test_word_regex_alnum_contiguous():
    assert _WORD_RE.findall("v2.0 release") == ["v2", "0", "release"]


def test_word_regex_non_ascii_only():
    assert _WORD_RE.findall("中文 🚀 测试") == []
