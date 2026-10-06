"""公开客户端 API。"""

from collections.abc import Callable

from netclient.transport import send_with_retry


def get(send: Callable[[], str], *, retries: int = 0) -> str:
    """执行 GET；网络失败时按 retries 重试。"""
    return send_with_retry(send, retries=retries)
