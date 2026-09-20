"""Oracle HMAC verification for the documented webhook header."""

import hashlib
import hmac


def verify_signature(body: bytes, header: object, secret: bytes) -> bool:
    """严格解析 sha256=<hex>，再以 constant-time 方式比较 digest。"""

    if not isinstance(header, str) or not header.startswith("sha256="):
        return False
    provided = header.removeprefix("sha256=")
    expected = hmac.new(secret, body, hashlib.sha256).hexdigest()
    if len(provided) != len(expected):
        return False
    return hmac.compare_digest(expected, provided)
