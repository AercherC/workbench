"""Webhook API entry point."""

from .handler import handle_request


def accept_webhook(body: bytes, headers: dict[str, object], secret: bytes) -> bool:
    """返回请求是否通过签名验证。"""

    return handle_request(body, headers, secret)
