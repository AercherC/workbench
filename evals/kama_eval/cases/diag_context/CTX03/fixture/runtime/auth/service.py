"""生产路径：签发会话令牌。"""

from __future__ import annotations

from auth_v2.tokens import issue_token, TOKEN_TTL_SECONDS


def issue_session_token(user_id: str) -> dict:
    token = issue_token(user_id)
    return {"user_id": user_id, "token": token, "ttl_seconds": TOKEN_TTL_SECONDS}
