from profiles.cache import Cache
from profiles.service import ProfileService
from profiles.store import Store


def test_update_does_not_evict_other_users() -> None:
    store, cache = Store(), Cache()
    store.write("u1", "one")
    store.write("u2", "two")
    service = ProfileService(store, cache)
    service.get("u1")
    service.get("u2")
    service.update("u1", "changed")
    assert cache.get("u2") == "two"
