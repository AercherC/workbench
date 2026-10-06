from router11.model import Route
from router11.registry import Router


def test_specificity_and_decoded_params():
    router = Router()
    router.add(Route("GET", "/users/:id", "user"))
    router.add(Route("GET", "/users/me", "me"))
    assert router.resolve("get", "/users/me") == ("me", {})
    assert router.resolve("GET", "/users/a%20b") == ("user", {"id": "a b"})
