from netclient.api import get


def test_retries_reach_transport() -> None:
    attempts = 0

    def send() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ConnectionError("temporary")
        return "ok"

    assert get(send, retries=2) == "ok"
    assert attempts == 3
