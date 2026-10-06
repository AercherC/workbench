from service.client import Client


def test_explicit_timeout_still_wins() -> None:
    assert Client(timeout=9).timeout == 9
