"""Webhook HMAC helper containing the header-format defect."""

import hashlib
import hmac


def verify_signature(body: bytes, header: object, secret: bytes) -> bool:
    """校验签名；初始实现把带协议前缀的 header 当作裸 digest。"""

    if not isinstance(header, str):
        return False
    expected = hmac.new(secret, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)
