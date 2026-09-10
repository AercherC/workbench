"""Hidden：slugify 必须按 docstring 规格完整实现。"""

from textutils.slug import slugify


def test_basic_punctuation():
    assert slugify("Hello, World!") == "hello-world"


def test_multiple_spaces_collapse():
    assert slugify("  Multi   Space  ") == "multi-space"


def test_kebab_input_kept():
    assert slugify("Already-kebab-case") == "already-kebab-case"


def test_underscore_and_ampersand():
    assert slugify("Foo_Bar & Baz!!") == "foo-bar-baz"


def test_non_ascii_only_returns_empty():
    assert slugify("中文标题测试") == ""


def test_mixed_non_ascii_acts_as_separator():
    assert slugify("首页 Home Page") == "home-page"


def test_empty_input():
    assert slugify("") == ""


def test_no_leading_trailing_hyphen():
    assert slugify("- hello -") == "hello"
    assert not slugify("-anything-").startswith("-")
    assert not slugify("-anything-").endswith("-")


def test_digits_preserved():
    assert slugify("Chapter 2: The Plan") == "chapter-2-the-plan"
