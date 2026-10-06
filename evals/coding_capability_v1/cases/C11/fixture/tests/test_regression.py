from profiles.cache import Cache
from profiles.service import ProfileService
from profiles.store import Store


def test_uncached_read_populates_cache() -> None:
    store, cache = Store(), Cache()
    store.write("u1", "value")
    service = ProfileService(store, cache)
    assert service.get("u1") == "value"
    assert cache.get("u1") == "value"
