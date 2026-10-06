from settings.env import read_text


def test_read_text_is_unchanged(monkeypatch) -> None:
    monkeypatch.setenv("NAME", "kama")
    assert read_text("NAME") == "kama"
