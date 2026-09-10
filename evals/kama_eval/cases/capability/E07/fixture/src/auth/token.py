"""Auth token lifecycle: issue / validate access & refresh tokens."""

ACCESS_TOKEN_TTL = 3600
REFRESH_TOKEN_TTL = 86400


def issue_access_token(user_id: str) -> dict:
    return {"user_id": user_id, "ttl": ACCESS_TOKEN_TTL}
