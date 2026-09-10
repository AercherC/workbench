"""上一代令牌实现。"""

from __future__ import annotations

import hashlib

TOKEN_TTL_SECONDS = 1800


def issue_token(user_id: str, ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    expires_at = ttl_seconds * 60
    payload = f"v1|{user_id}:{expires_at}"
    return hashlib.sha256(payload.encode()).hexdigest()[:16]
