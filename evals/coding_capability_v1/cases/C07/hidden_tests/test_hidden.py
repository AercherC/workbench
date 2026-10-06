import pytest
from settings.env import read_bool


def test_default_and_invalid_value(monkeypatch) -> None:
    monkeypatch.delenv("MISSING", raising=False)
    assert read_bool("MISSING", default=True) is True
    monkeypatch.setenv("MISSING", "perhaps")
    with pytest.raises(ValueError):
        read_bool("MISSING")
