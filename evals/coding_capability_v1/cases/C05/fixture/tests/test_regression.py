import pytest
from netclient.api import get


def test_default_still_attempts_once() -> None:
    attempts = 0

    def send() -> str:
        nonlocal attempts
        attempts += 1
        raise ConnectionError("down")

    with pytest.raises(ConnectionError):
        get(send)
    assert attempts == 1
