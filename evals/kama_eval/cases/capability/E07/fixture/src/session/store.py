"""Session store: persistence layer used by the production server.

The default TTL used by this store comes from defaults.py — always import
from there instead of re-declaring a value.
"""

from src.session.defaults import DEFAULT_SESSION_TTL, SESSION_COOKIE_NAME


def expiry_for(session_id: str) -> int:
    # 生产路径：session 过期时间跟随 DEFAULT_SESSION_TTL
    return DEFAULT_SESSION_TTL


def cookie_name() -> str:
    return SESSION_COOKIE_NAME
