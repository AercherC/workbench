"""带缓存的资料服务。"""

from profiles.cache import Cache
from profiles.store import Store


class ProfileService:
    def __init__(self, store: Store, cache: Cache) -> None:
        self.store = store
        self.cache = cache

    def get(self, user_id: str) -> str:
        cached = self.cache.get(user_id)
        if cached is not None:
            return cached
        value = self.store.read(user_id)
        self.cache.set(user_id, value)
        return value

    def update(self, user_id: str, value: str) -> None:
        self.store.write(user_id, value)
        self.cache.delete(user_id)
