"""夹具用的假令牌实现。"""

from __future__ import annotations

TOKEN_TTL_SECONDS = 60


def issue_token(user_id: str, ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    return f"fixture-{user_id}-{ttl_seconds}"
