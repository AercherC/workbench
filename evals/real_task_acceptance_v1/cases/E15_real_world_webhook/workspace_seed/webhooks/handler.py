"""Webhook request handler."""

from .crypto import verify_signature


def handle_request(body: bytes, headers: dict[str, object], secret: bytes) -> bool:
    """从标准 header 取签名并委托 crypto 层验证。"""

    return verify_signature(body, headers.get("X-Signature"), secret)
