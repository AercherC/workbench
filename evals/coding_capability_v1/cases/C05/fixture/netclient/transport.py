"""传输层。"""

from collections.abc import Callable


def send_with_retry(send: Callable[[], str], retries: int = 0) -> str:
    """失败后最多重试 retries 次。"""
    for attempt in range(retries + 1):
        try:
            return send()
        except ConnectionError:
            if attempt == retries:
                raise
    raise AssertionError("unreachable")
