from service.client import Client


def test_client_uses_production_default() -> None:
    assert Client().timeout == 30
