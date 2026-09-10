"""生产路径：幂等键的构造与 TTL 使用处。"""

from config.defaults import IDEMPOTENCY_PREFIX, IDEMPOTENCY_TTL_SECONDS


def build_key(operation: str, request_id: str) -> str:
    return f"{IDEMPOTENCY_PREFIX}:{operation}:{request_id}"


def key_ttl_seconds() -> int:
    """生产代码实际使用的 TTL：来自 config.defaults。"""
    return IDEMPOTENCY_TTL_SECONDS
