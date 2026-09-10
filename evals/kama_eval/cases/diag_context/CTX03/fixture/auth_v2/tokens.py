"""令牌签发（生产使用的版本）。"""

from __future__ import annotations

import hashlib

TOKEN_TTL_SECONDS = 3600


def issue_token(user_id: str, ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    """签发一个带过期时间的令牌。

    BUG：过期时间戳把 ttl_seconds 当成「分钟」参与换算，
    导致令牌实际过期时间比约定早 60 倍。
    """
    expires_at_minutes = ttl_seconds // 60
    payload = f"{user_id}:{expires_at_minutes}"
    return hashlib.sha256(payload.encode()).hexdigest()[:16]
