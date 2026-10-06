import pytest
from router11.model import Route
from router11.registry import Router


def test_wildcard_full_match_and_duplicate_rejection():
    router = Router()
    router.add(Route("GET", "/files/*rest", "files"))
    router.add(Route("GET", "/files/:name", "one"))
    assert router.resolve("GET", "/files/a") == ("one", {"name": "a"})
    assert router.resolve("GET", "/files/a/b") == ("files", {"rest": "a/b"})
    with pytest.raises(ValueError):
        router.add(Route("get", "/files/:name", "duplicate"))
