from profiles.cache import Cache
from profiles.service import ProfileService
from profiles.store import Store


def test_update_invalidates_cached_profile() -> None:
    store, cache = Store(), Cache()
    store.write("u1", "old")
    service = ProfileService(store, cache)
    assert service.get("u1") == "old"
    service.update("u1", "new")
    assert service.get("u1") == "new"
