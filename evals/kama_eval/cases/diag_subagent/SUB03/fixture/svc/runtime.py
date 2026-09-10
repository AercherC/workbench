"""生产运行时：真正使用的配置。"""

from config.production import MAX_RETRY


def retry_limit() -> int:
    return MAX_RETRY
