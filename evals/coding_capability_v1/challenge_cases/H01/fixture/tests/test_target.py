from locator1.api import resolve


def test_api_normalizes_resource_key():
    assert resolve("  ALPHA ") == 10
