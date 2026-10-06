from router11.registry import Router


def test_unknown_route_remains_none():
    assert Router().resolve("GET", "/missing") is None
