from config.defaults import REQUEST_TIMEOUT
from service.client import Client


def test_client_tracks_authoritative_constant() -> None:
    assert Client().timeout == REQUEST_TIMEOUT
