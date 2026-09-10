"""历史遗留令牌实现。"""

from __future__ import annotations

import hashlib

TOKEN_TTL_SECONDS = 7200


def issue_token(user_id: str, ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    payload = f"legacy|{user_id}:{ttl_seconds}"
    return hashlib.sha256(payload.encode()).hexdigest()[:16]
