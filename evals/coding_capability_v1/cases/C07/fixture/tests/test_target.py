from settings.env import read_bool


def test_common_boolean_values(monkeypatch) -> None:
    monkeypatch.setenv("FEATURE", "YeS")
    assert read_bool("FEATURE") is True
    monkeypatch.setenv("FEATURE", "0")
    assert read_bool("FEATURE") is False
