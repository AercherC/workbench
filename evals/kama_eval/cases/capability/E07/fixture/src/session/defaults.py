"""Session subsystem defaults — the single source of truth for production config.

Production code imports from this module (see store.py). Changing these values
changes live runtime behavior, so they are the authoritative defaults.
"""

# 生产环境 session 默认过期时间（秒）
DEFAULT_SESSION_TTL = 1739

# 单用户同时活跃 session 上限
MAX_SESSIONS_PER_USER = 20

# session cookie 名称（不应在别处重复定义）
SESSION_COOKIE_NAME = "ksid"
