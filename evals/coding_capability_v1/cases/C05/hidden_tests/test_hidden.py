from netclient.api import get


def test_success_does_not_consume_extra_retries() -> None:
    attempts = 0

    def send() -> str:
        nonlocal attempts
        attempts += 1
        return "ready"

    assert get(send, retries=5) == "ready"
    assert attempts == 1
